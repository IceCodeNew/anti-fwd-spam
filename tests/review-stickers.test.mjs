import assert from 'node:assert/strict';
import { test } from 'node:test';
import images from './sticker-images.json' with { type: 'json' };
import { message, report, token } from './telegram-fake.mjs';
import { database, dispatch, outboundRequests, runtime, setBindings, telegram } from './worker-runtime.mjs';

const secret = 'review-test-secret';
const headers = { 'x-review-secret': secret };
const get = (query = 'update_id=71', options = {}) =>
  runtime.dispatchFetch('https://worker.test/reviews/stickers?' + query, { headers, ...options });
const image = (index, version) => get(`update_id=71&index=${index}&version=${version}`);
const still = { file_id: 'private-id', is_video: false, is_animated: false, set_name: 'Test_Set' };
const set = { name: 'Test_Set', title: 'Greetings', stickers: [still,
  { ...still, is_video: true, thumbnail: { file_id: 'thumb' } }, { ...still, is_animated: true }] };

async function queue(listed = false, sticker = still) {
  await setBindings({ REVIEW_SECRET: secret });
  const target = message();
  if (sticker) {
    delete target.text;
    target.sticker = { ...sticker, type: 'regular', width: 128, height: 64, file_unique_id: 'unique' };
  }
  const update = report(target);
  if (!listed) update.message.from = message(82, 42).from;
  telegram.send(target);
  telegram.send(update.message);
  assert.equal((await dispatch(update)).status, 200);
  telegram.faults.set('getStickerSet', () => Response.json({ ok: true, result: set }));
  outboundRequests.length = 0;
}

test('review stickers require auth, GET and only a bounded queue ID or versioned index', async () => {
  await setBindings({ REVIEW_SECRET: undefined });
  assert.equal((await get()).status, 404);
  await queue();
  assert.equal((await get(undefined, { headers: {} })).status, 401);
  assert.equal((await get(undefined, { headers: { 'x-review-secret': 'wrong' } })).status, 401);
  assert.equal((await get(undefined, { method: 'POST' })).status, 405);
  for (const q of ['', 'update_id=-1', 'update_id=0', 'update_id=4503599627370496',
    'update_id=71&', 'update_id=71&update_id=71', 'update_id=71&file_id=x', 'update_id=71&url=https://example.invalid',
    'update_id=71&set_name=other', 'update_id=71&index=0', 'update_id=71&index=1&version=foo']) {
    assert.equal((await get(q)).status, 400, q);
  }
  for (const i of ['-1', '01', '0.5', '200', '../x']) assert.equal((await image(i, '0'.repeat(64))).status, 400);
  assert.equal((await get('update_id=72')).status, 404);
  assert.deepEqual(outboundRequests, []);
});

for (const listed of [false, true]) {
  test(`read retained ${listed ? 'listed' : 'pending'} evidence without moderation, writes or file ID exposure`, async () => {
    await queue(listed);
    const row = () => database.prepare('SELECT * FROM pending_reviews WHERE update_id = 71').first();
    const before = await row();
    assert.equal(before.resolved_at !== null, listed);
    const response = await get();
    assert.equal(response.status, 200);
    assert.equal(response.headers.get('cache-control'), 'no-store');
    const manifest = await response.json();
    const { version } = manifest;
    assert.match(version, /^[a-f0-9]{64}$/);
    assert.deepEqual(manifest, { title: 'Greetings', total: 3, missing: [2], version });
    for (const [index, id, bytes] of [[0, 'private-id', images.ordinary], [1, 'thumb', images.promo]]) {
      telegram.files.set(id, { path: `stickers/${id}.webp`, response: new Response(Buffer.from(bytes, 'base64')) });
      assert.deepEqual(await (await image(index, version)).json(), { index, version, image: 'data:image/webp;base64,' + bytes });
    }
    assert.equal((await image(2, version)).status, 503);
    assert.equal((await image(3, version)).status, 400);
    telegram.faults.set('getStickerSet', () => Response.json({ ok: true, result: { ...set, stickers: [...set.stickers].reverse() } }));
    assert.equal((await image(0, version)).status, 409);
    assert.deepEqual(await row(), before);
    assert.ok(outboundRequests.length <= 10);
    assert.ok(outboundRequests.every(url => /\/(getStickerSet|getFile|stickers\/[\w-]+\.webp)$/.test(url)));
  });
}

for (const sticker of [null, { ...still, set_name: '../evil' }, { ...still, set_name: 'bad__name' }]) {
  test(`reject absent or invalid sticker evidence: ${sticker?.set_name}`, async () => {
    await queue(false, sticker);
    assert.equal((await get()).status, 404);
    assert.deepEqual(outboundRequests, []);
  });
}

test('expired and cleared payloads cannot fetch images', async () => {
  await queue();
  await database.prepare('UPDATE pending_reviews SET expires_at = 1').run();
  assert.equal((await get()).status, 404);
  await database.prepare("UPDATE pending_reviews SET expires_at = 4000000000, resolved_at = 1, payload_json = ''").run();
  assert.equal((await get()).status, 404);
  assert.deepEqual(outboundRequests, []);
});

test('fail closed on unsafe paths, redirects, invalid bytes and oversized or mismatched responses', async () => {
  await queue();
  const { version } = await (await get()).json();
  const redirect = () => Response.redirect('https://example.invalid/');
  for (const file of [
    { path: '../secret', response: new Response('bad') },
    { path: 'stickers/a', response: redirect() },
    { path: 'stickers/a', response: new Response('<svg/>') },
    { path: 'stickers/a', response: new Response(new Uint8Array(1048577)) },
  ]) {
    telegram.files.set('private-id', file);
    const response = await image(0, version);
    assert.equal(response.status, 503);
    assert.deepEqual(await response.json(), { error: 'sticker image unavailable', index: 0 });
  }
  for (const result of [{ ...set, title: token }, { ...set, name: 'other' },
    { ...set, stickers: Array(201).fill(still) }, { ...set, pad: 'x'.repeat(524288) }, null]) {
    telegram.faults.set('getStickerSet', () => Response.json({ ok: true, result }));
    const response = await get();
    assert.equal(response.status, 503);
    assert.deepEqual(await response.json(), { error: 'sticker set unavailable' });
  }
  telegram.faults.set('getStickerSet', redirect);
  assert.equal((await get()).status, 503);
  assert.ok(outboundRequests.every(url => url.startsWith('https://api.telegram.org/') && !url.endsWith('/secret')));
});

test('a pending private forward retains its version across handle refreshes and rejects a changed still', async () => {
  await setBindings({ REVIEW_SECRET: secret });
  const forward = { ...message(120, 42), chat: { id: 42, type: 'private' },
    forward_origin: { type: 'hidden_user', date: 1, sender_user_name: 'Hidden sender' },
    sticker: { ...still, type: 'regular', width: 128, height: 64, file_unique_id: 'stable' } };
  delete forward.text;
  telegram.send(forward);
  assert.equal((await dispatch({ update_id: 71, message: forward })).status, 200);
  const current = { ...forward.sticker };
  telegram.faults.set('getStickerSet', () => Response.json({ ok: true, result: { ...set, stickers: [current] } }));
  const { version } = await (await get()).json();
  assert.match(version, /^[a-f0-9]{64}$/);
  current.file_id = 'refreshed';
  const file = { path: 'stickers/refreshed.webp', response: new Response(Buffer.from(images.ordinary, 'base64')) };
  telegram.files.set(current.file_id, file);
  assert.deepEqual(await (await image(0, version)).json(), { index: 0, version, image: 'data:image/webp;base64,' + images.ordinary });
  file.response = new Response(Uint8Array.of(0xff, 0xd8, 0xff));
  assert.equal((await image(0, version)).status, 503);
  current.file_unique_id = 'replacement';
  assert.equal((await image(0, version)).status, 409);
});
