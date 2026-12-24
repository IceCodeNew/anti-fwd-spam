import assert from 'node:assert/strict';
import { test } from 'node:test';
import { message } from './telegram-fake.mjs';
import { database, dispatch, model, runtime, setBindings, telegram, tick } from './worker-runtime.mjs';

const reviewSecret = 'review-test-secret';
const reviewHeaders = { 'x-review-secret': reviewSecret };

function unlistedReport(updateId = 800) {
  const target = { ...message(81, 33), text: 'An offer the filters missed' };
  return {
    update_id: updateId,
    message: {
      ...message(95, 42), reply_to_message: target, text: '@test_gate_bot spam',
      entities: [{ type: 'mention', offset: 0, length: 14 }],
    },
  };
}

async function pending(headers = reviewHeaders) {
  return runtime.dispatchFetch('https://worker.test/reviews/pending', { headers });
}

async function samples(headers = reviewHeaders) {
  return runtime.dispatchFetch('https://worker.test/reviews/samples', { headers });
}

async function instructions(headers = reviewHeaders) {
  return runtime.dispatchFetch('https://worker.test/reviews/instructions', { headers });
}

function listedReport(updateId = 802) {
  const target = { ...message(81, 33), text: 'An offer the filters missed' };
  return {
    update_id: updateId,
    message: {
      ...message(95, 11), reply_to_message: target, text: '@test_gate_bot spam',
      entities: [{ type: 'mention', offset: 0, length: 14 }],
    },
  };
}

async function resolve(updateId, verdict) {
  return runtime.dispatchFetch('https://worker.test/reviews/resolve', {
    method: 'POST',
    headers: { ...reviewHeaders, 'content-type': 'application/json' },
    body: JSON.stringify({ update_id: updateId, verdict }),
  });
}

test('user: Given no review secret, When the review endpoints are called, Then they do not exist', async () => {
  await setBindings({ REVIEW_SECRET: undefined });
  assert.equal((await pending()).status, 404);
  assert.equal((await resolve(800, 'spam')).status, 404);
  assert.equal((await samples()).status, 404);
  assert.equal((await instructions()).status, 404);
});

test('user: Given a review secret, When a reviewer fetches the decision instructions, Then the Worker serves the model\u2019s own instructions', async () => {
  await setBindings({ REVIEW_SECRET: reviewSecret });
  const wrong = await instructions({ 'x-review-secret': 'wrong' });
  assert.equal(wrong.status, 401);
  const served = await instructions();
  assert.equal(served.status, 200);
  const { instructions: text } = await served.json();
  assert.ok(text.startsWith('当前发送者是否正在发布群聊垃圾广告'));
  const posted = await runtime.dispatchFetch('https://worker.test/reviews/instructions', {
    method: 'POST',
    headers: reviewHeaders,
  });
  assert.equal(posted.status, 405);
});

test('user: Given a review secret, When a reviewer smoke-tests resolve with an unqueued update ID, Then the probe is rejected without action', async () => {
  await setBindings({ REVIEW_SECRET: reviewSecret });
  const wrong = await runtime.dispatchFetch('https://worker.test/reviews/resolve', {
    method: 'POST',
    headers: { 'x-review-secret': 'wrong', 'content-type': 'application/json' },
    body: JSON.stringify({ update_id: 999999999999, verdict: 'not_spam' }),
  });
  assert.equal(wrong.status, 401);
  const probe = await resolve(999999999999, 'not_spam');
  assert.equal(probe.status, 404);
  assert.deepEqual(await probe.json(), { result: 'review not found' });
  const { reviews } = await (await pending()).json();
  assert.equal(reviews.length, 0);
});

test('user: Given a review secret, When an unlisted member reports spam, Then a reviewer can fetch and resolve it', async () => {
  await setBindings({ REVIEW_SECRET: reviewSecret });
  assert.equal((await pending({ 'x-review-secret': 'wrong' })).status, 401);
  const update = unlistedReport();
  telegram.send(update.message.reply_to_message);
  telegram.send(update.message);
  telegram.members.set(33, { status: 'member' });
  assert.equal((await dispatch(update)).status, 200);
  assert.equal(telegram.has(81), true);

  const listed = await pending();
  assert.equal(listed.status, 200);
  const { reviews } = await listed.json();
  assert.equal(reviews.length, 1);
  assert.equal(reviews[0].update_id, 800);
  assert.equal(reviews[0].target_message_id, 81);
  assert.equal(reviews[0].payload.target.state.message.text, 'An offer the filters missed');
  assert.equal(reviews[0].payload.spam_threshold, 0.9);

  const resolved = await resolve(800, 'spam');
  assert.equal(resolved.status, 200);
  assert.equal(telegram.has(81), false);
  assert.equal(telegram.has(95), false);
  assert.equal(telegram.canJoin(33), false);
  const row = await database.prepare('SELECT verdict, outcome FROM pending_reviews WHERE update_id = 800').first();
  assert.deepEqual({ verdict: row.verdict, outcome: row.outcome }, { verdict: 'spam', outcome: 'banned' });
  const { reviews: remaining } = await (await pending()).json();
  assert.equal(remaining.length, 0);
});

test('user: Given a queued report, When the verdict is not spam, Then the message remains', async () => {
  await setBindings({ REVIEW_SECRET: reviewSecret });
  const update = unlistedReport(801);
  telegram.send(update.message.reply_to_message);
  telegram.send(update.message);
  assert.equal((await dispatch(update)).status, 200);
  assert.equal((await resolve(801, 'not_spam')).status, 200);
  assert.equal(telegram.has(81), true);
  const row = await database.prepare('SELECT verdict, outcome FROM pending_reviews WHERE update_id = 801').first();
  assert.deepEqual({ verdict: row.verdict, outcome: row.outcome }, { verdict: 'not_spam', outcome: 'kept' });
});

function privateForward(updateId, text, submitter = 42) {
  return {
    update_id: updateId,
    message: {
      ...message(120, submitter), chat: { id: submitter, type: 'private' }, text,
      forward_origin: { type: 'hidden_user', date: 1, sender_user_name: 'Hidden sender' },
    },
  };
}

test('user: Given an unlisted private forward, When a reviewer confirms it, Then it is recorded without moderation', async () => {
  await setBindings({ REVIEW_SECRET: reviewSecret });
  const update = privateForward(810, 'An offer the filters missed');
  telegram.send(update.message);
  assert.equal((await dispatch(update)).status, 200);
  assert.equal(telegram.has(120, 42), true);
  const { reviews } = await (await pending()).json();
  assert.equal(reviews.length, 1);
  assert.equal(reviews[0].payload.kind, 'dm_sample');
  assert.equal(reviews[0].payload.submitter, 'unlisted');
  assert.deepEqual(await (await resolve(810, 'spam')).json(), { result: 'review resolved; sample_recorded' });
  // A resolved row has an empty payload, which the pending limits must tolerate.
  assert.equal((await dispatch(privateForward(811, 'Another missed offer'))).status, 200);
  assert.deepEqual((await (await pending()).json()).reviews.map(review => review.update_id), [811]);
});

test('user: Given a private forward existing rules intercept, When it arrives, Then the bot explains and deletes it', async () => {
  await setBindings({ REVIEW_SECRET: reviewSecret });
  const update = privateForward(812, '💰💰💰💰');
  telegram.send(update.message);
  assert.equal((await dispatch(update)).status, 200);
  assert.equal(telegram.replies.length, 1);
  assert.equal(telegram.replies[0].chat.id, 42);
  assert.equal(telegram.replies[0].reply_to_message.message_id, 120);
  assert.match(telegram.replies[0].text, /现有规则已能拦截/);
  assert.equal(telegram.has(120, 42), false);
  assert.equal((await (await pending()).json()).reviews.length, 0);
});

test('user: Given a private forward the live model intercepts, When it arrives, Then the bot explains, deletes and closes it', async () => {
  await setBindings({ REVIEW_SECRET: reviewSecret });
  model.probability = 0.9;
  const update = privateForward(813, 'An offer only the model recognizes');
  telegram.send(update.message);
  assert.equal((await dispatch(update)).status, 200);
  assert.equal(telegram.replies.length, 1);
  assert.match(telegram.replies[0].text, /现有规则已能拦截/);
  assert.equal(telegram.has(120, 42), false);
  assert.equal((await (await pending()).json()).reviews.length, 0);
  const row = await database.prepare('SELECT verdict, outcome FROM pending_reviews WHERE update_id = 813').first();
  assert.deepEqual({ verdict: row.verdict, outcome: row.outcome }, { verdict: 'spam', outcome: 'covered' });
});

test('user: Given a rate-limited explanation for a private forward, When the scheduled retry runs, Then the sample closes', async () => {
  await setBindings({ REVIEW_SECRET: reviewSecret });
  model.probability = 0.9;
  telegram.faults.set('sendMessage', () => Response.json({ ok: false, error_code: 429 }, { status: 429 }));
  const update = privateForward(814, 'An offer only the model recognizes');
  telegram.send(update.message);
  assert.equal((await dispatch(update)).status, 200);
  assert.equal(telegram.has(120, 42), true);
  assert.equal((await (await pending()).json()).reviews.length, 1);
  telegram.faults.clear();
  await tick(telegram.now + 120);
  assert.equal(telegram.replies.length, 1);
  assert.equal(telegram.has(120, 42), false);
  assert.equal((await (await pending()).json()).reviews.length, 0);
});

test('user: Given a listed reporter reports spam, When it is acted on, Then it is exposed as a sample', async () => {
  await setBindings({ REVIEW_SECRET: reviewSecret });
  assert.equal((await samples({ 'x-review-secret': 'wrong' })).status, 401);
  await database.prepare('INSERT INTO member_activity VALUES (123,-10012,33,10)').run();
  const update = listedReport();
  telegram.send(update.message.reply_to_message);
  telegram.send(update.message);
  telegram.members.set(33, { status: 'member' });
  assert.equal((await dispatch(update)).status, 200);
  assert.equal(telegram.has(81), false);
  assert.equal(telegram.canJoin(33), false);

  const { reviews } = await (await pending()).json();
  assert.equal(reviews.length, 0);
  const listed = await samples();
  assert.equal(listed.status, 200);
  const { samples: rows } = await listed.json();
  assert.equal(rows.length, 1);
  assert.equal(rows[0].update_id, 802);
  assert.equal(rows[0].outcome, 'banned');
  assert.equal(rows[0].payload.target.state.message.text, 'An offer the filters missed');
  assert.equal(rows[0].payload.spam_threshold, 0.95);
});

test('user: pending reports retain the reported sender’s threshold when their history changes', async () => {
  await setBindings({ REVIEW_SECRET: reviewSecret });
  await database.prepare('INSERT INTO member_activity VALUES (123,-10012,33,9), (123,-10012,42,10), (123,-10013,33,10)').run();
  const first = unlistedReport();
  assert.equal((await dispatch(first)).status, 200);
  await database.prepare('UPDATE member_activity SET matured_count = 10 WHERE user_id = 33 AND chat_id = -10012').run();
  assert.equal((await dispatch(first)).status, 200);
  const next = unlistedReport(801);
  next.message.message_id = 96;
  next.message.reply_to_message = message(82, 33);
  assert.equal((await dispatch(next)).status, 200);
  const { reviews } = await (await pending()).json();
  assert.deepEqual(reviews.map(row => [row.update_id, row.payload.spam_threshold]), [[800, 0.90], [801, 0.95]]);
});

test('user: Given more samples than fit on one page, When a reviewer advances past a sample ID, Then later samples are returned without repeats', async () => {
  await setBindings({ REVIEW_SECRET: reviewSecret });
  for (const [updateId, messageId, sender] of [[803, 83, 34], [802, 81, 33]]) {
    const update = listedReport(updateId);
    update.message.message_id = messageId + 100;
    update.message.reply_to_message = message(messageId, sender);
    telegram.send(update.message.reply_to_message);
    telegram.send(update.message);
    telegram.members.set(sender, { status: 'member' });
    assert.equal((await dispatch(update)).status, 200);
  }

  async function page(query) {
    const response = await runtime.dispatchFetch(`https://worker.test/reviews/samples?limit=1${query}`, {
      headers: reviewHeaders,
    });
    assert.equal(response.status, 200);
    const { samples: rows } = await response.json();
    return rows.map(row => row.update_id);
  }

  assert.deepEqual(await page(''), [802]);
  assert.deepEqual(await page('&after_update_id=802'), [803]);
  assert.deepEqual(await page('&after_update_id=803'), []);
  const invalid = await runtime.dispatchFetch('https://worker.test/reviews/samples?after_update_id=invalid', {
    headers: reviewHeaders,
  });
  assert.equal(invalid.status, 400);
});
