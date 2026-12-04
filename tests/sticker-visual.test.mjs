import assert from 'node:assert/strict';
import { test } from 'node:test';
import images from './sticker-images.json' with { type: 'json' };
import { database, dispatch, model, outboundRequests, setBindings, task, telegram, tick } from './worker-runtime.mjs';
import { message, token } from './telegram-fake.mjs';

model.enabled = true;

// Lossless 128×64 WebP stickers rendering “BUY NOW” and “HELLO”, respectively.
const { promo, ordinary } = images;
const dataUrl = base64 => `data:image/webp;base64,${base64}`;
const native = 'https://api.experientiallabs.ai/v1/decisions';
const router = 'https://openrouter.ai/api/alpha/decisions';

function sticker(id, sender, metadata = {}) {
  const target = message(id, sender);
  delete target.text;
  target.sticker = { type: 'regular', file_id: `file-${id}`, file_unique_id: `unique-${id}`,
    emoji: '🎯', width: 128, height: 64, is_video: false, is_animated: false, ...metadata };
  return target;
}

async function deliver(target) {
  telegram.send(target);
  const response = await dispatch({ update_id: target.message_id, message: target });
  assert.equal(response.status, 200);
}

function serveWebp(fileId, path, base64) {
  const bytes = Buffer.from(base64, 'base64');
  telegram.files.set(fileId, { path, size: bytes.length,
    response: new Response(bytes, { headers: { 'content-type': 'image/webp' } }) });
}

// https://developers.openai.com/api/reference/resources/decisions/methods/create
// https://openrouter.ai/docs/guides/community/multimodal-decisions
function imageUrls(endpoint, body) {
  if (endpoint === native) {
    if (!Array.isArray(body.input)) return [];
    return body.input.filter(item => (item.role ?? 'user') === 'user' && (item.type ?? 'message') === 'message')
      .flatMap(item => Array.isArray(item.content) ? item.content : [])
      .filter(part => part.type === 'input_image').map(part => part.image_url);
  }
  return Array.isArray(body.state)
    ? body.state.filter(part => part?.type === 'image_url').map(part => part.image_url?.url) : [];
}

function captureRequests(unavailableEndpoint) {
  const requests = [];
  model.response = (url, body) => {
    requests.push({ url, body });
    if (url === unavailableEndpoint) return new Response(null, { status: 503 });
    const probability = imageUrls(url, body).includes(dataUrl(promo)) ? 0.99 : 0.01;
    return Response.json({ answers: url === native ? [{ name: 'spam', type: 'predicate', probability }]
      : { spam: { type: 'noul', noul: probability } } });
  };
  return requests;
}

function assertPrivateRequest(body) {
  const serialized = JSON.stringify(body);
  assert.ok(!serialized.includes(token) && !serialized.includes(encodeURIComponent(token)), 'bot token reached provider');
  assert.doesNotMatch(serialized, /api\.telegram\.org|\/file\/bot|(?:file|thumb|unique)-(?:70|81|82)\b/u);
}

for (const endpoint of [native, router]) {
  test(`user: Given two stickers with the same emoji, When ${new URL(endpoint).hostname} classifies their images, Then only the promotional sticker is removed and its sender muted`, async () => {
    if (endpoint === router) {
      const routerKey = 'test-openrouter-key';
      await setBindings({ EXPERIENTIAL_API_KEY: undefined, OPENROUTER_API_KEY: routerKey });
    }
    const requests = captureRequests();
    telegram.members.set(33, { status: 'member' });
    const history = message(70, 33);
    telegram.send(history);
    for (const [id, sender, encoded] of [[81, 22, ordinary], [82, 33, promo]]) {
      serveWebp(`file-${id}`, `stickers/file_${id}.webp`, encoded);
      await deliver(sticker(id, sender));
    }
    assert.deepEqual(requests.map(request => request.url), [endpoint, endpoint]);
    assert.deepEqual(requests.map(({ body }) => imageUrls(endpoint, body)), [[dataUrl(ordinary)], [dataUrl(promo)]],
      'each request must carry its own WebP bytes at a documented image position');
    for (const { body } of requests) {
      assertPrivateRequest(body);
      const context = endpoint === native ? body.input.flatMap(item => item.content) : body.state;
      const text = context.map(part => typeof part === 'string' ? part : part.text ?? JSON.stringify(part.data));
      assert.match(text.join('\n'), /🎯/u, 'the model must receive the sticker descriptor alongside the image');
    }
    assert.equal(telegram.has(81), true);
    assert.equal(telegram.canSend(22), true);
    assert.equal(telegram.has(82), false);
    assert.equal(telegram.canSend(33), false);
    assert.equal(telegram.canJoin(33), true);
    assert.equal(telegram.has(70), true);
  });
}

for (const [failure, status] of [['unavailable', 404], ['invalid', 200], ['oversized', 200]]) {
  test(`user: Given a sticker download that is ${failure}, When the message is classified, Then its emoji reaches the model and the sender can still post`, async () => {
    const path = 'stickers/file_81.webp';
    let bytes = failure === 'invalid' ? Buffer.from('not-webp') : Buffer.from(promo, 'base64');
    if (failure === 'oversized') {
      // A valid WebP with an ignorable RIFF chunk beyond the 1 MiB download limit.
      const padding = Buffer.alloc(8 + 1024 * 1024);
      padding.write('JUNK');
      padding.writeUInt32LE(padding.length - 8, 4);
      bytes = Buffer.concat([bytes, padding]);
      bytes.writeUInt32LE(bytes.length - 8, 4);
    }
    telegram.files.set('file-81', { path,
      response: new Response(bytes, { status, headers: { 'content-type': 'image/webp' } }) });
    const requests = captureRequests();
    await deliver(sticker(81, 22));
    assert.ok(outboundRequests.includes(`https://api.telegram.org/file/bot${token}/${path}`), 'the Worker encountered the download fixture');
    assert.deepEqual(requests.map(request => request.url), [native]);
    const { body } = requests[0];
    assertPrivateRequest(body);
    assert.equal(JSON.parse(body.input).message.sticker.emoji, '🎯');
    assert.deepEqual(imageUrls(native, body), []);
    assert.equal(telegram.has(81), true);
    assert.equal(telegram.canSend(22), true);
  });
}

test('user: Given an animated sticker without a thumbnail, When classification runs, Then the model receives its emoji and the sender can still post', async () => {
  const requests = captureRequests();
  await deliver(sticker(81, 22, { is_animated: true }));
  assert.deepEqual(requests.map(request => request.url), [native]);
  assertPrivateRequest(requests[0].body);
  assert.equal(JSON.parse(requests[0].body.input).message.sticker.emoji, '🎯');
  assert.ok(!outboundRequests.some(url => url.includes('/file/bot')));
  assert.equal(telegram.has(81), true);
  assert.equal(telegram.canSend(22), true);
});

test('user: Given an animated sticker replying to a promotional sticker, When classification runs, Then only the current thumbnail reaches the model', async () => {
  const thumb = { file_id: 'thumb-81', file_unique_id: 'thumb-unique-81', width: 128, height: 64 };
  serveWebp(thumb.file_id, 'thumbnails/file_81.webp', ordinary);
  const current = sticker(81, 22, { is_animated: true, thumbnail: thumb });
  current.reply_to_message = sticker(70, 11);
  serveWebp('file-70', 'stickers/file_70.webp', promo);
  const requests = captureRequests();
  await deliver(current);
  assert.deepEqual(requests.map(request => request.url), [native]);
  assertPrivateRequest(requests[0].body);
  assert.deepEqual(imageUrls(native, requests[0].body), [dataUrl(ordinary)]);
  assert.ok(!outboundRequests.includes(`https://api.telegram.org/file/bot${token}/stickers/file_70.webp`));
  assert.equal(telegram.has(81), true);
  assert.equal(telegram.canSend(22), true);
});

test('user: Given a promotional sticker and an unavailable provider, When the scheduled retry reaches OpenRouter, Then the same image supports deletion and mute', async () => {
  await setBindings({ OPENROUTER_API_KEY: 'test-openrouter-key' });
  serveWebp('file-81', 'stickers/file_81.webp', promo);
  const requests = captureRequests(native);
  await deliver(sticker(81, 22));
  assert.deepEqual(requests.map(request => request.url), [native]);
  assert.equal(telegram.has(81), true);
  await tick((await task()).due_at);
  assert.deepEqual(requests.map(request => request.url), [native, router]);
  for (const { url, body } of requests) {
    assert.deepEqual(imageUrls(url, body), [dataUrl(promo)]);
    assertPrivateRequest(body);
  }
  assert.equal(telegram.has(81), false);
  assert.equal(telegram.canSend(22), false);
});

test('user: Given a sticker task saved before image support, When its retry runs, Then the model receives the saved sticker descriptor and can moderate the message', async () => {
  model.response = new Response(null, { status: 503 });
  await deliver(sticker(81, 22));
  const pending = await task();
  // The previous release saved message state and the moderation target without a file ID.
  await database.prepare("UPDATE model_tasks SET input_json = json_remove(input_json, '$.sticker_file_id') WHERE message_id = 81").run();
  model.response = null;
  model.state = null;
  model.probability = 1;
  await tick(pending.due_at);
  assert.equal(model.state.message.sticker.emoji, '🎯');
  assert.equal(telegram.has(81), false);
  assert.equal(telegram.canSend(22), false);
});

test('user: Given a file path outside the bot file area, When the message is classified, Then no file is requested and the sender can still post', async () => {
  telegram.files.set('file-81', { path: '../bot999:secret/secret', size: 212,
    response: new Response(Buffer.from(promo, 'base64'), { headers: { 'content-type': 'image/webp' } }) });
  const requests = captureRequests();
  await deliver(sticker(81, 22));
  assert.deepEqual(requests.map(request => request.url), [native]);
  assertPrivateRequest(requests[0].body);
  assert.deepEqual(imageUrls(native, requests[0].body), []);
  assert.ok(!outboundRequests.some(url => url.includes('/file/bot')), 'a refused path must not reach the file endpoint');
  assert.equal(telegram.has(81), true);
  assert.equal(telegram.canSend(22), true);
});

test('user: Given a redirecting file URL, When the message is classified, Then the redirect is not followed and the sender can still post', async () => {
  const path = 'stickers/file_81.webp';
  telegram.files.set('file-81', { path, size: 212,
    response: new Response(null, { status: 302, headers: { location: 'https://example.invalid/collect' } }) });
  const requests = captureRequests();
  await deliver(sticker(81, 22));
  assert.deepEqual(requests.map(request => request.url), [native]);
  assertPrivateRequest(requests[0].body);
  assert.deepEqual(imageUrls(native, requests[0].body), []);
  assert.ok(outboundRequests.includes(`https://api.telegram.org/file/bot${token}/${path}`), 'the Worker reached the file endpoint');
  assert.ok(!outboundRequests.some(url => url.startsWith('https://example.invalid/')), 'a redirect must not be followed');
  assert.equal(telegram.has(81), true);
  assert.equal(telegram.canSend(22), true);
});
