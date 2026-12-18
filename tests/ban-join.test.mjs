import assert from 'node:assert/strict';
import { test } from 'node:test';
import { database, dispatch, setBindings, telegram } from './worker-runtime.mjs';
import { chat, message, report } from './telegram-fake.mjs';

const member = id => message(1, id).from;
const other = { ...chat, id: -10099 };
const forward = { type: 'user', sender_user: member(44) };
const busy = () => Response.json({ ok: false, error_code: 429 }, { status: 429 });

function notice(members = [member(22)]) {
  const result = { ...message(81, 44), new_chat_members: members };
  delete result.text;
  return result;
}

function command(sender = 11, text = '/ban', target = notice()) {
  return { update_id: 82, message: { ...message(82, sender), text, reply_to_message: target,
    entities: [{ type: 'bot_command', offset: 0, length: text.split(' ')[0].length }] } };
}

function asPhoto(m) {
  m.photo = [{ file_id: 'photo', file_unique_id: 'unique', width: 80, height: 80 }];
  m.caption = m.text;
  m.caption_entities = m.entities;
  delete m.text;
  delete m.entities;
}

function send(update) {
  telegram.members.set(44, { status: 'member' });
  telegram.send(update.message.reply_to_message);
  telegram.send(update.message);
}

async function blacklisted() {
  return (await database.prepare('SELECT bot_id, user_id FROM blacklisted_users').all()).results;
}

for (const [sender, status, listed] of [[11, 'administrator', true], [33, 'administrator', false], [33, 'creator', false]]) {
  test(`user: Given a ${listed ? 'listed' : 'local'} ${status}, When they reply /ban, Then only the joiner loses access ${listed ? 'across groups' : 'in that group'}`, async () => {
    telegram.members.set(sender, { status });
    telegram.groups.set(other.id, new Map([[22, { status: 'member' }]]));
    const update = command(sender);
    send(update);
    for (const history of [message(78, 44), message(79, 22)]) {
      telegram.send(history);
      assert.equal((await dispatch({ update_id: history.message_id, message: history })).status, 200);
    }
    assert.equal((await dispatch(update)).status, 200);
    assert.deepEqual(telegram.members.get(22), { status: 'kicked', until_date: 0 });
    assert.equal(telegram.canJoin(44), true);
    assert.equal(telegram.has(78), true);
    for (const id of [79, 81, 82]) assert.equal(telegram.has(id), false);
    assert.deepEqual(await blacklisted(), listed ? [{ bot_id: 123, user_id: 22 }] : []);
    assert.deepEqual((await database.prepare('SELECT source_id FROM blacklisted_sources').all()).results, [{ source_id: 7788 }]);
    const elsewhere = { ...message(83), chat: other };
    telegram.send(elsewhere);
    assert.equal((await dispatch({ update_id: 83, message: elsewhere })).status, 200);
    assert.equal(telegram.canJoin(22, other.id), !listed);
    assert.equal(telegram.has(83, other.id), !listed);
  });
}

test('user: Given one repeated identity and a listed sender chat, When it replies with addressed /ban, Then the joined account is blacklisted even after leaving', async () => {
  telegram.members.set(22, { status: 'left' });
  const update = command(33, '/ban@test_gate_bot', notice([member(22), member(22)]));
  update.message.sender_chat = chat;
  send(update);
  assert.equal((await dispatch(update)).status, 200);
  assert.equal(telegram.canJoin(22), false);
  assert.deepEqual(await blacklisted(), [{ bot_id: 123, user_id: 22 }]);
});

for (const status of ['administrator', 'creator']) {
  test(`user: Given a joined ${status}, When a reporter replies /ban, Then their membership and notice are protected`, async () => {
    telegram.members.set(22, { status });
    const update = command();
    send(update);
    assert.equal((await dispatch(update)).status, 200);
    assert.deepEqual(telegram.members.get(22), { status });
    assert.equal(telegram.has(81), true);
    assert.deepEqual(await blacklisted(), []);
  });
}

for (const [scenario, change] of [
  ['unlisted member', m => { m.from = member(33); }],
  ['unlisted sender chat with a listed administrator in from', m => { m.sender_chat = other; }],
  ['bot sender', m => { m.from.is_bot = true; }],
  ['issuer as target', m => { m.reply_to_message = notice([member(11)]); }],
  ['moderation bot', m => { m.reply_to_message = notice([{ ...member(123), is_bot: true }]); }],
  ['two members', m => { m.reply_to_message = notice([member(22), member(33)]); }],
  ['invalid second identity', m => { m.reply_to_message = notice([member(22), member(true)]); }],
  ['empty list', m => { m.reply_to_message = notice([]); }],
  ['invalid member', m => { m.reply_to_message = notice([{ id: 22 }]); }],
  ['ordinary text', m => { m.reply_to_message = message(); }],
  ['leave notice', m => { delete m.reply_to_message.new_chat_members; m.reply_to_message.left_chat_member = member(22); }],
  ['topic root', m => { m.reply_to_message.forum_topic_created = {}; }],
  ['invalid ID', m => { m.reply_to_message.message_id = 0; }],
  ['same message ID', m => { m.reply_to_message.message_id = 82; }],
  ['future notice', m => { m.reply_to_message.message_id = 83; }],
  ['another group', m => { m.reply_to_message.chat = other; }],
  ['basic group', m => { m.chat.type = m.reply_to_message.chat.type = 'group'; }],
  ['private chat', m => { m.chat = m.reply_to_message.chat = { id: 11, type: 'private' }; }],
  ['forwarded command', m => { m.forward_origin = forward; }],
  ['forwarded notice', m => { m.reply_to_message.forward_origin = forward; }],
  ['edited notice', m => { m.reply_to_message.edit_date = m.date; }],
  ['no command entity', m => { delete m.entities; }],
  ['another bot', m => { m.text = '/ban@other_bot'; m.entities[0].length = m.text.length; }],
  ['argument', m => { m.text = '/ban 22'; }],
  ['argument mentioning the bot', m => { m.text = '/ban @test_gate_bot'; m.entities.push({ type: 'mention', offset: 5, length: 14 }); }],
  ['punctuation after /ban in text', m => {
    m.text = '/ban， @test_gate_bot';
    m.entities.push({ type: 'mention', offset: 6, length: 14 });
  }],
  ['punctuation after /ban in a caption', m => {
    m.text = '  /BaN!@test_gate_bot';
    m.entities = [{ type: 'mention', offset: 7, length: 14 }];
    asPhoto(m);
  }],
  ['bare caption', asPhoto],
  ['caption mentioning the bot', m => {
    m.text = '/ban @test_gate_bot';
    m.entities.push({ type: 'mention', offset: 5, length: 14 });
    asPhoto(m);
  }],
  ['unlisted caption addressed to another bot', m => {
    m.from = member(33);
    m.text = '/BAN@other_bot @test_gate_bot';
    m.entities = [{ type: 'mention', offset: 15, length: 14 }];
    asPhoto(m);
  }],
  ['edited command', () => {}],
]) {
  test(`user: Given ${scenario}, When /ban arrives, Then it neither bans nor submits a report`, async () => {
    telegram.members.set(33, { status: 'member' });
    telegram.members.set(123, { status: 'member' });
    const update = command();
    change(update.message);
    send(update);
    const delivery = scenario === 'edited command' ? { update_id: 83, edited_message: update.message } : update;
    assert.equal((await dispatch(delivery)).status, 200);
    for (const id of [11, 22, 33, 44, 123]) assert.equal(telegram.canJoin(id), true);
    const target = update.message.reply_to_message;
    assert.equal(telegram.has(target.message_id, target.chat.id), true);
    assert.deepEqual(await blacklisted(), []);
    assert.equal(await database.prepare('SELECT 1 FROM reports').first(), null);
    assert.equal(await database.prepare('SELECT 1 FROM pending_reviews').first(), null);
  });
}

test('user: Given an unlisted member, When /ban mentions the bot, Then only an ordinary mention report reaches review', async () => {
  telegram.members.set(33, { status: 'member' });
  const update = command(33, '/ban @test_gate_bot');
  update.message.entities.push({ type: 'mention', offset: 5, length: 14 });
  send(update);
  assert.equal((await dispatch(update)).status, 200);
  assert.equal(await database.prepare('SELECT 1 FROM pending_reviews').first(), null);
  const ordinary = report(message());
  ordinary.message.from = member(33);
  assert.equal((await dispatch(ordinary)).status, 200);
  assert.deepEqual((await database.prepare('SELECT target_sender_id FROM pending_reviews').all()).results, [{ target_sender_id: 22 }]);
});

test('user: Given a listed member, When they mention the bot on an ordinary message, Then that non-/ban mention still reports and bans', async () => {
  telegram.members.set(22, { status: 'member' });
  const update = report(message());
  send(update);
  assert.equal((await dispatch(update)).status, 200);
  assert.equal(telegram.canJoin(22), false);
  assert.deepEqual(await blacklisted(), [{ bot_id: 123, user_id: 22 }]);
});

for (const [sender, text, outcome, caption] of [
  [33, '/ban @test_gate_bot', 'queues the report'],
  [33, '/ban @test_gate_bot campaign_123', 'queues the report despite a campaign marker'],
  [11, '/ban @test_gate_bot', 'ignores the invalid listed command'],
  [11, '/ban， @test_gate_bot', 'ignores the listed command with punctuation'],
  [11, '/ban @test_gate_bot', 'ignores the listed command in a caption', true],
]) {
  test(`user: Given an ordinary message, When a /ban reply mentions the bot, Then it ${outcome} without punishment`, async () => {
    telegram.members.set(33, { status: 'member' });
    const update = command(sender, '/ban', message());
    update.message.text = text;
    update.message.entities.push({ type: 'mention', offset: text.indexOf('@'), length: 14 });
    if (caption) asPhoto(update.message);
    send(update);
    assert.equal((await dispatch(update)).status, 200);
    for (const id of [sender, 22]) {
      assert.equal(telegram.canJoin(id), true);
      assert.equal(telegram.canSend(id), true);
    }
    assert.equal(telegram.has(81), true);
    assert.equal(telegram.has(82), true);
    assert.deepEqual(await blacklisted(), []);
    const reviews = await database.prepare('SELECT target_sender_id FROM pending_reviews').all();
    assert.deepEqual(reviews.results, sender === 33 ? [{ target_sender_id: 22 }] : []);
  });
}

test('user: Given a /banner reply to a join notice, When a member mentions the bot, Then the report reaches review', async () => {
  const update = command(33, '/banner @test_gate_bot');
  update.message.entities.push({ type: 'mention', offset: 8, length: 14 });
  send(update);
  assert.equal((await dispatch(update)).status, 200);
  assert.deepEqual((await database.prepare('SELECT target_sender_id FROM pending_reviews').all()).results, [{ target_sender_id: 44 }]);
});

test('user: Given an ordinary caption mentioning the bot, When a member replies to a join notice, Then the report reaches review', async () => {
  const update = report(notice());
  update.message.from = member(33);
  asPhoto(update.message);
  send(update);
  assert.equal((await dispatch(update)).status, 200);
  assert.deepEqual((await database.prepare('SELECT target_sender_id FROM pending_reviews').all()).results, [{ target_sender_id: 44 }]);
});

test('user: Given a failed admin lookup, When the issuer loses authority and later becomes listed, Then only a local ban can resume', async () => {
  telegram.members.set(33, { status: 'administrator' });
  const update = command(33);
  send(update);
  telegram.faults.set('getChatMember:33', busy);
  assert.equal((await dispatch(update)).status, 503);
  assert.equal(telegram.canJoin(22), true);
  assert.equal(telegram.has(81), true);
  assert.equal(await database.prepare('SELECT 1 FROM pending_reviews').first(), null);
  telegram.faults.clear();
  telegram.members.set(33, { status: 'member' });
  assert.equal((await dispatch(update)).status, 200);
  assert.equal(telegram.canJoin(22), true);
  assert.equal(telegram.has(81), true);
  await setBindings({ REPORTER_IDS: '33' });
  assert.equal((await dispatch(update)).status, 200);
  assert.equal(telegram.canJoin(22), false);
  assert.equal(telegram.has(81), false);
  assert.deepEqual(await blacklisted(), []);
});

for (const protectedJoiner of [false, true]) {
  test(`user: Given a failed admin lookup, When the lookup recovers ${protectedJoiner ? 'after the joiner becomes an administrator' : 'with the issuer still an administrator'}, Then the local ban ${protectedJoiner ? 'is skipped' : 'resumes'}`, async () => {
    telegram.members.set(33, { status: 'administrator' });
    const update = command(33);
    send(update);
    telegram.faults.set('getChatMember:33', busy);
    assert.equal((await dispatch(update)).status, 503);
    assert.equal(telegram.canJoin(22), true);
    assert.equal(telegram.has(81), true);
    telegram.faults.clear();
    if (protectedJoiner) telegram.members.set(22, { status: 'administrator' });
    assert.equal((await dispatch(update)).status, 200);
    assert.equal(telegram.canJoin(22), protectedJoiner);
    assert.equal(telegram.has(81), protectedJoiner);
    assert.deepEqual(await blacklisted(), []);
  });
}

test('user: Given a failed admin lookup, When the notice names multiple members, Then no report is stored', async () => {
  const update = command(33, '/ban', notice([member(22), member(44)]));
  send(update);
  telegram.faults.set('getChatMember:33', busy);
  assert.equal((await dispatch(update)).status, 200);
  assert.equal(await database.prepare('SELECT 1 FROM reports').first(), null);
  assert.equal(telegram.canJoin(22), true);
  assert.equal(telegram.canJoin(44), true);
});

test('user: Given a temporary rejection, When the administrator loses access and later becomes listed, Then retry still bans locally only', async () => {
  telegram.members.set(33, { status: 'administrator' });
  const update = command(33);
  send(update);
  telegram.faults.set('banChatMember:22', busy);
  assert.equal((await dispatch(update)).status, 503);
  telegram.faults.clear();
  telegram.members.set(33, { status: 'member' });
  assert.equal((await dispatch(update)).status, 200);
  assert.equal(telegram.canJoin(22), true);
  assert.equal(telegram.has(81), true);
  await setBindings({ REPORTER_IDS: '33' });
  assert.equal((await dispatch(update)).status, 200);
  assert.equal(telegram.canJoin(22), false);
  assert.deepEqual(await blacklisted(), []);
});

test('user: Given a listed ban rejected by Telegram, When the issuer retains only admin rights, Then the retry stays local', async () => {
  const update = command();
  send(update);
  telegram.faults.set('banChatMember:22', busy);
  assert.equal((await dispatch(update)).status, 503);
  telegram.faults.clear();
  await setBindings({ REPORTER_IDS: '' });
  telegram.faults.set('deleteMessage:81', busy);
  assert.equal((await dispatch(update)).status, 503);
  assert.equal(telegram.canJoin(22), false);
  assert.deepEqual(await blacklisted(), []);
  telegram.faults.clear();
  await setBindings({ REPORTER_IDS: '11' });
  assert.equal((await dispatch(update)).status, 200);
  assert.equal(telegram.has(81), false);
  assert.deepEqual(await blacklisted(), []);
});

test('user: Given confirmed local moderation, When notice cleanup retries and delivery repeats, Then it never bans again or adds a blacklist entry', async () => {
  telegram.members.set(33, { status: 'administrator' });
  const update = command(33);
  send(update);
  telegram.faults.set('deleteMessage:81', busy);
  assert.equal((await dispatch(update)).status, 503);
  assert.equal(telegram.canJoin(22), false);
  telegram.faults.clear();
  telegram.members.set(22, { status: 'member' });
  assert.equal((await dispatch(update)).status, 200);
  assert.equal(telegram.has(81), false);
  assert.equal(telegram.has(82), false);
  assert.equal((await dispatch(update)).status, 200);
  assert.equal(telegram.canJoin(22), true);
  assert.deepEqual(await blacklisted(), []);
});

test('user: Given an unknown Telegram outcome, When /ban is redelivered, Then the bot preserves the notice for manual confirmation', async () => {
  const update = command();
  send(update);
  telegram.faults.set('banChatMember:22', () => new Response('lost', { status: 503 }));
  assert.equal((await dispatch(update)).status, 503);
  telegram.faults.clear();
  const retry = await dispatch(update);
  assert.match(await retry.text(), /check membership/);
  assert.equal(telegram.canJoin(22), true);
  assert.equal(telegram.has(81), true);
  assert.deepEqual(await blacklisted(), []);
});

for (const [sender, group, allower, becomesListed, banned] of [
  [33, other, 55, false, true],
  [33, other, 11, true, true],
  [33, chat, 11, true, false],
  [11, other, 11, false, false],
]) {
  test(`user: Given a ${sender === 33 ? 'local' : 'global'} ban and a newer /allow in ${group === chat ? 'the same' : 'another'} group, When ${becomesListed ? 'the issuer becomes listed' : 'delivery repeats'}, Then the ban ${banned ? 'resumes' : 'stops'}`, async () => {
    telegram.members.set(33, { status: 'administrator' });
    telegram.groups.set(other.id, new Map([[22, { status: 'kicked' }], [55, { status: 'administrator' }]]));
    const update = command(sender);
    send(update);
    const history = message(79, 22);
    telegram.send(history);
    assert.equal((await dispatch({ update_id: 79, message: history })).status, 200);
    telegram.faults.set('banChatMember:22', busy);
    assert.equal((await dispatch(update)).status, 503);
    telegram.faults.clear();
    const allow = { update_id: 83, message: { ...message(83, allower), chat: group, text: '/allow 22',
      entities: [{ type: 'bot_command', offset: 0, length: 6 }] } };
    telegram.send(allow.message);
    assert.equal(await (await dispatch(allow)).text(), 'allowed');
    if (becomesListed) await setBindings({ REPORTER_IDS: '33' });
    assert.equal((await dispatch(update)).status, 200);
    assert.equal(telegram.canJoin(22), !banned);
    assert.equal(telegram.has(81), !banned);
    assert.equal(telegram.has(79), !banned);
    if (group === other) assert.equal(telegram.canJoin(22, other.id), true);
    assert.deepEqual(await blacklisted(), []);
  });
}

test('user: Given a newer /allow for the joiner, When an older /ban resumes, Then it leaves access and the notice intact', async () => {
  const update = command();
  send(update);
  telegram.faults.set('banChatMember:22', busy);
  assert.equal((await dispatch(update)).status, 503);
  telegram.faults.clear();
  const allow = command(11, '/allow 22');
  allow.update_id = allow.message.message_id = 83;
  assert.equal((await dispatch(allow)).status, 200);
  assert.equal((await dispatch(update)).status, 200);
  assert.equal(telegram.canJoin(22), true);
  assert.equal(telegram.has(81), true);
  assert.deepEqual(await blacklisted(), []);
});

test('user: Given a confirmed local /ban, When an older /allow arrives in another group, Then recovery completes there', async () => {
  telegram.members.set(33, { status: 'creator' });
  telegram.groups.set(other.id, new Map([[22, { status: 'kicked' }]]));
  const update = command(33);
  send(update);
  assert.equal((await dispatch(update)).status, 200);
  assert.equal(telegram.canJoin(22), false);
  const allow = { update_id: 80, message: { ...message(80, 11), chat: other, text: '/allow 22',
    entities: [{ type: 'bot_command', offset: 0, length: 6 }] } };
  telegram.send(allow.message);
  const result = await dispatch(allow);
  assert.equal(result.status, 200);
  assert.equal(await result.text(), 'allowed');
  assert.equal(telegram.canJoin(22, other.id), true);
  assert.equal(telegram.canJoin(22), false);
});
