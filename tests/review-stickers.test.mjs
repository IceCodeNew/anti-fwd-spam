import assert from 'node:assert/strict';
import { test } from 'node:test';
import images from './sticker-images.json' with { type: 'json' };
import { message, report } from './telegram-fake.mjs';
import { database, dispatch, outboundRequests, runtime, setBindings, telegram } from './worker-runtime.mjs';

const headers = { 'x-review-secret': 'review-test-secret' };
const get = (query = 'update_id=71', options = {}) =>
  runtime.dispatchFetch('https://worker.test/reviews/stickers?' + query, { headers, ...options });
const sticker = { file_id: 'sent-sticker', file_unique_id: 'unique', type: 'regular', width: 128, height: 64 };
const still = { image: 'data:image/webp;base64,' + images.ordinary };
const serve = id => telegram.files.set(id, {
  path: 'stickers/still.webp', response: new Response(Buffer.from(images.ordinary, 'base64')),
});

test('only a valid retained ID can request a sticker', async () => {
  await setBindings({ REVIEW_SECRET: undefined });
  assert.equal((await get()).status, 404);
  await setBindings({ REVIEW_SECRET: headers['x-review-secret'] });
  assert.equal((await get(undefined, { headers: {} })).status, 401);
  assert.equal((await get(undefined, { method: 'POST' })).status, 405);
  for (const query of ['update_id=0', 'update_id=4503599627370496', 'update_id=71&update_id=72',
    'update_id=71&file_id=other', 'update_id=71&set_name=other', 'update_id=71&url=https://example.invalid']) {
    assert.equal((await get(query)).status, 400);
  }
  assert.equal((await get()).status, 404);
  assert.deepEqual(outboundRequests, []);
  for (const id of [71, 72]) {
    const target = { ...message(id + 10), reply_to_message: { ...message(60), sticker } };
    if (id === 72) target.sticker = { ...sticker, is_animated: true };
    const update = report(target);
    update.update_id = id;
    update.message.from = message(82, 42).from;
    assert.equal(await (await dispatch(update)).text(), 'report recorded');
    assert.ok(await database.prepare('SELECT 1 FROM pending_reviews WHERE update_id = ?').bind(id).first());
    outboundRequests.length = 0;
    assert.equal((await get('update_id=' + id)).status, 404);
    assert.deepEqual(outboundRequests, []);
  }
});

for (const listed of [false, true]) {
  test(`read the exact sticker from a ${listed ? 'listed sample' : 'pending report'}`, async () => {
    await setBindings({ REVIEW_SECRET: headers['x-review-secret'] });
    const update = report({ ...message(), sticker });
    if (!listed) update.message.from = message(82, 42).from;
    telegram.send(update.message.reply_to_message);
    telegram.send(update.message);
    assert.equal((await dispatch(update)).status, 200);
    const row = () => database.prepare('SELECT * FROM pending_reviews WHERE update_id = 71').first();
    const before = await row();
    assert.equal(before.resolved_at !== null, listed);
    serve(sticker.file_id);
    outboundRequests.length = 0;
    const response = await get();
    assert.equal(response.headers.get('cache-control'), 'no-store');
    assert.deepEqual(await response.json(), still);
    assert.deepEqual(outboundRequests.map(url => new URL(url).pathname.split('/').at(-1)), ['getFile', 'still.webp']);
    assert.deepEqual(await row(), before);
    telegram.files.get(sticker.file_id).response = Response.redirect('https://example.invalid/');
    const redirected = await get();
    assert.equal(redirected.status, 503);
    assert.deepEqual(await redirected.json(), { error: 'sticker image unavailable' });
    assert.ok(outboundRequests.every(url => new URL(url).hostname === 'api.telegram.org'));
    await database.prepare('UPDATE pending_reviews SET expires_at = 1').run();
    assert.equal((await get()).status, 404);
  });
}

test('a private video forward serves its thumbnail and keeps the file ID private', async () => {
  await setBindings({ REVIEW_SECRET: headers['x-review-secret'] });
  const forwarded = { ...message(120, 42), chat: { id: 42, type: 'private' },
    forward_origin: { type: 'hidden_user', date: 1, sender_user_name: 'Test sender' },
    sticker: { ...sticker, is_video: true, thumbnail: { file_id: 'private-thumbnail' } } };
  telegram.send(forwarded);
  assert.equal((await dispatch({ update_id: 71, message: forwarded })).status, 200);
  const response = await runtime.dispatchFetch('https://worker.test/reviews/pending', { headers });
  const { reviews } = await response.json();
  assert.equal(reviews[0].payload.kind, 'dm_sample');
  assert.ok(!JSON.stringify(reviews).includes('private-thumbnail'));
  serve('private-thumbnail');
  assert.deepEqual(await (await get()).json(), still);
  await database.prepare("UPDATE pending_reviews SET payload_json = ''").run();
  assert.equal((await get()).status, 404);
});
