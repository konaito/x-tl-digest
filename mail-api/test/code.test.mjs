import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import vm from 'node:vm';

const CODE = readFileSync(new URL('../src/Code.js', import.meta.url), 'utf8');
const TOKEN = '0123456789abcdef'.repeat(4);
const TO = 'agent@example.com';
const ACCOUNT_ADDRESS = 'owner@example.com';

function load({ props = { TOKEN }, aliases = [], sendError = null } = {}) {
  const drafts = [];
  const logs = [];
  const gas = {
    PropertiesService: {
      getScriptProperties: () => ({ getProperty: (key) => (key in props ? props[key] : null) }),
    },
    Utilities: {
      DigestAlgorithm: { SHA_256: 'SHA_256' },
      Charset: { UTF_8: 'UTF_8' },
      computeDigest: (algorithm, value, charset) => {
        assert.equal(algorithm, 'SHA_256');
        assert.equal(charset, 'UTF_8');
        return Array.from(createHash('sha256').update(value, 'utf8').digest(), (b) => (b << 24) >> 24);
      },
    },
    GmailApp: {
      getAliases: () => aliases.slice(),
      createDraft: (to, subject, body, options) => {
        if (sendError) throw new Error(sendError);
        drafts.push(JSON.parse(JSON.stringify({ to, subject, body, options })));
        const id = `msg-${drafts.length}`;
        const address = options.from || ACCOUNT_ADDRESS;
        return {
          send: () => ({
            getId: () => id,
            getFrom: () => (options.name ? `${options.name} <${address}>` : address),
          }),
        };
      },
    },
    ContentService: {
      MimeType: { JSON: 'application/json' },
      createTextOutput: (content) => {
        const output = {
          content,
          mimeType: null,
          setMimeType(mimeType) {
            output.mimeType = mimeType;
            return output;
          },
        };
        return output;
      },
    },
    console: { log: (m) => logs.push(m), error: (m) => logs.push(m) },
  };
  vm.createContext(gas);
  vm.runInContext(CODE, gas, { filename: 'Code.js' });
  return { gas, drafts, logs };
}

function post(gas, body) {
  const contents = typeof body === 'string' ? body : JSON.stringify(body);
  return parseOutput(gas.doPost({ postData: { contents, type: 'application/json' } }));
}

function parseOutput(output) {
  assert.equal(output.mimeType, 'application/json');
  return JSON.parse(output.content);
}

// digest.py の _send_email_once が組み立てる JSON と同じ形。
function digestPayload({ to = [TO], name } = {}) {
  const payload = { token: TOKEN, to: to.join(','), subject: 'ダイジェスト', html: '<p>本文</p>', text: '本文' };
  if (name) payload.name = name;
  return payload;
}

function assertRejected(res, error) {
  assert.deepEqual(res, { ok: false, error });
}

test('digest.py の JSON を受けて送り、ok と messageId と from だけを返す', () => {
  const { gas, drafts } = load();
  const res = post(gas, digestPayload());
  assert.deepEqual(res, { ok: true, messageId: 'msg-1', from: ACCOUNT_ADDRESS });
  assert.deepEqual(drafts, [{
    to: TO,
    subject: 'ダイジェスト',
    body: '本文',
    options: { htmlBody: '<p>本文</p>' },
  }]);
});

test('FROM を設定すると from に渡し、設定しなければ渡さない', () => {
  const withFrom = load({ props: { TOKEN, FROM: 'news@example.org' } });
  assert.equal(post(withFrom.gas, digestPayload()).from, 'news@example.org');
  assert.equal(withFrom.drafts[0].options.from, 'news@example.org');

  const withoutFrom = load();
  post(withoutFrom.gas, digestPayload());
  assert.equal('from' in withoutFrom.drafts[0].options, false);
});

test('FROM がアドレスの形でなければ送らない', () => {
  const { gas, drafts } = load({ props: { TOKEN, FROM: 'not an address' } });
  assertRejected(post(gas, digestPayload()), 'server FROM is not a single email address');
  assert.equal(drafts.length, 0);
});

test('表示名はリクエストの name、SENDER_NAME の順に使い、どちらも無ければ渡さない', () => {
  const props = { TOKEN, SENDER_NAME: 'Digest Bot' };
  const fromRequest = load({ props });
  assert.equal(post(fromRequest.gas, digestPayload({ name: 'Weekly' })).from, `Weekly <${ACCOUNT_ADDRESS}>`);

  const fromProperty = load({ props });
  post(fromProperty.gas, digestPayload());
  assert.equal(fromProperty.drafts[0].options.name, 'Digest Bot');

  const none = load();
  post(none.gas, digestPayload());
  assert.equal('name' in none.drafts[0].options, false);
});

test('宛先が2件だと送らない（digest.py の to は1件だけにする）', () => {
  const { gas, drafts } = load();
  assertRejected(post(gas, digestPayload({ to: [TO, 'other@example.com'] })), 'to must be a single email address');
  assert.equal(drafts.length, 0);
});

test('TOKEN が未設定か短ければ、正しい token でも送らない', () => {
  const unset = load({ props: {} });
  assertRejected(post(unset.gas, digestPayload()), 'server token is not configured');
  assert.equal(unset.drafts.length, 0);

  const short = load({ props: { TOKEN: 'short' } });
  assertRejected(post(short.gas, { ...digestPayload(), token: 'short' }), 'server token is too short');
  assert.equal(short.drafts.length, 0);
});

test('token が違う、無い、文字列でないときは unauthorized を返して送らない', () => {
  const { gas, drafts } = load();
  for (const token of [TOKEN.slice(0, -1) + 'x', TOKEN + 'x', '', undefined, 123, null]) {
    assertRejected(post(gas, { ...digestPayload(), token }), 'unauthorized');
  }
  assert.equal(drafts.length, 0);
});

test('Script Properties の TOKEN の前後の空白は無視する', () => {
  const { gas } = load({ props: { TOKEN: ` ${TOKEN}\n` } });
  assert.equal(post(gas, digestPayload()).ok, true);
});

test('token が合えば、宛先の許可リストを持たずにどの宛先にも送る', () => {
  const { gas, drafts } = load({ props: { TOKEN, ALLOWED_TO: 'old@example.com' } });
  assert.equal(post(gas, digestPayload({ to: ['reader@example.net'] })).ok, true);
  assert.equal(post(gas, { ...digestPayload(), to: ' Reader2@Example.org\n' }).ok, true);
  assert.deepEqual(drafts.map((d) => d.to), ['reader@example.net', 'Reader2@Example.org']);
});

test('宛先が無い、文字列でない、アドレスの形でないときは送らない', () => {
  const { gas, drafts } = load();
  assertRejected(post(gas, { ...digestPayload(), to: undefined }), 'to is required');
  assertRejected(post(gas, { ...digestPayload(), to: ['reader@example.net'] }), 'to is required');
  for (const to of ['', 'reader', 'reader@example', 'a@example.com; b@example.com', 'Reader <reader@example.net>']) {
    assertRejected(post(gas, { ...digestPayload(), to }), 'to must be a single email address');
  }
  assert.equal(drafts.length, 0);
});

test('件名と本文の検査', () => {
  const { gas, drafts } = load();
  assertRejected(post(gas, { ...digestPayload(), subject: '' }), 'subject is required');
  assertRejected(post(gas, { ...digestPayload(), subject: '1行目\nBcc: x@example.com' }), 'subject must not contain line breaks');
  assertRejected(post(gas, { ...digestPayload(), subject: 'a'.repeat(501) }), 'subject is too long');
  assertRejected(post(gas, { token: TOKEN, to: TO, subject: '件名' }), 'html or text is required');
  assertRejected(post(gas, { ...digestPayload(), html: 1 }), 'html must be a string');
  assertRejected(post(gas, { ...digestPayload(), name: 'a\r\nb' }), 'name must not contain line breaks');
  assertRejected(post(gas, { ...digestPayload(), replyTo: 'a@example.com,b@example.com' }), 'replyTo must be a single email address');
  assert.equal(drafts.length, 0);
});

test('本文が JSON のオブジェクトでなければ送らない', () => {
  const { gas, drafts } = load();
  assertRejected(parseOutput(gas.doPost(undefined)), 'empty body');
  assertRejected(parseOutput(gas.doPost({ parameter: {} })), 'empty body');
  assertRejected(post(gas, 'token=x'), 'body is not JSON');
  assertRejected(post(gas, '[1,2]'), 'body must be a JSON object');
  assertRejected(post(gas, 'null'), 'body must be a JSON object');
  assert.equal(drafts.length, 0);
});

test('Gmail の送信が例外を投げたら ok: false と理由を返す', () => {
  const { gas } = load({ sendError: 'Service invoked too many times for one day: email.' });
  assertRejected(post(gas, digestPayload()), 'Service invoked too many times for one day: email.');
});

test('GET は断る', () => {
  const { gas } = load();
  assertRejected(parseOutput(gas.doGet()), 'POST only');
});

test('authorize は設定を確かめ、FROM があれば別名にあることを確かめる', () => {
  assert.throws(() => load({ props: {} }).gas.authorize(), /server token is not configured/);

  const noFrom = load();
  noFrom.gas.authorize();
  assert.match(noFrom.logs.at(-1), /^ok: FROM is not set/);

  const props = { TOKEN, FROM: 'News@example.org' };
  assert.throws(() => load({ props, aliases: ['other@example.org'] }).gas.authorize(), /is not a send-as alias/);

  const alias = load({ props, aliases: ['news@example.org'] });
  alias.gas.authorize();
  assert.match(alias.logs.at(-1), /^ok: mail is sent from News@example.org/);
});
