// x-tl-digest のメール送信 API。設定とデプロイの手順は mail-api/README.md にある。

var MAX_SUBJECT_LENGTH = 500;
var MAX_BODY_LENGTH = 2 * 1024 * 1024;
var MIN_TOKEN_LENGTH = 32;
var EMAIL_RE = /^[^\s@,;<>"]+@[^\s@,;<>"]+\.[^\s@,;<>"]+$/;

// Apps Script は doPost が例外を投げても HTTP 200 で HTML のエラーページを返す。
// 呼び出し側が JSON の ok だけで成否を決められるよう、例外もすべて JSON で返す。
function doPost(e) {
  try {
    var req = parseRequest_(e);
    checkToken_(req.token);
    var mail = validateMail_(req);
    var result = sendMail_(mail);
    return json_({ ok: true, messageId: result.messageId, from: result.from });
  } catch (err) {
    var message = err && err.message ? err.message : String(err);
    console.error('doPost failed: ' + message);
    return json_({ ok: false, error: message });
  }
}

function doGet() {
  return json_({ ok: false, error: 'POST only' });
}

function property_(key) {
  return (PropertiesService.getScriptProperties().getProperty(key) || '').trim();
}

function parseRequest_(e) {
  if (!e || !e.postData || typeof e.postData.contents !== 'string') {
    throw new Error('empty body');
  }
  var req;
  try {
    req = JSON.parse(e.postData.contents);
  } catch (parseErr) {
    throw new Error('body is not JSON');
  }
  if (!req || typeof req !== 'object' || Array.isArray(req)) {
    throw new Error('body must be a JSON object');
  }
  return req;
}

function expectedToken_() {
  var token = property_('TOKEN');
  if (!token) throw new Error('server token is not configured');
  if (token.length < MIN_TOKEN_LENGTH) throw new Error('server token is too short');
  return token;
}

// 一致した先頭の長さで応答時間が変わらないよう、両方を SHA-256 にして長さをそろえ、全バイトを比べる。
function checkToken_(token) {
  var expected = expectedToken_();
  if (typeof token !== 'string' || token.length === 0) {
    throw new Error('unauthorized');
  }
  var a = Utilities.computeDigest(Utilities.DigestAlgorithm.SHA_256, token, Utilities.Charset.UTF_8);
  var b = Utilities.computeDigest(Utilities.DigestAlgorithm.SHA_256, expected, Utilities.Charset.UTF_8);
  var diff = 0;
  for (var i = 0; i < a.length; i++) {
    diff |= (a[i] ^ b[i]);
  }
  if (diff !== 0) {
    throw new Error('unauthorized');
  }
}

function allowedRecipients_() {
  return property_('ALLOWED_TO').split(',')
    .map(function (s) { return s.trim().toLowerCase(); })
    .filter(function (s) { return s.length > 0; });
}

function fromAddress_() {
  var from = property_('FROM');
  if (from === '') return null;
  if (!EMAIL_RE.test(from)) throw new Error('server FROM is not a single email address');
  return from;
}

function assertSingleLine_(value, field) {
  if (/[\r\n]/.test(value)) {
    throw new Error(field + ' must not contain line breaks');
  }
}

function optionalString_(req, field) {
  var value = req[field];
  if (value === undefined || value === null) return null;
  if (typeof value !== 'string') throw new Error(field + ' must be a string');
  return value;
}

function validateMail_(req) {
  if (typeof req.to !== 'string') throw new Error('to is required');
  var to = req.to.trim().toLowerCase();
  if (!EMAIL_RE.test(to)) throw new Error('to must be a single email address');
  if (allowedRecipients_().indexOf(to) === -1) throw new Error('to is not allowed');

  if (typeof req.subject !== 'string' || req.subject.trim() === '') {
    throw new Error('subject is required');
  }
  assertSingleLine_(req.subject, 'subject');
  if (req.subject.length > MAX_SUBJECT_LENGTH) throw new Error('subject is too long');

  var html = optionalString_(req, 'html');
  var text = optionalString_(req, 'text');
  if (!html && !text) throw new Error('html or text is required');
  if ((html || '').length + (text || '').length > MAX_BODY_LENGTH) {
    throw new Error('body is too large');
  }

  var replyTo = optionalString_(req, 'replyTo');
  if (replyTo !== null) {
    replyTo = replyTo.trim();
    if (!EMAIL_RE.test(replyTo)) throw new Error('replyTo must be a single email address');
  }

  var name = optionalString_(req, 'name');
  if (name === null || name.trim() === '') name = property_('SENDER_NAME') || null;
  if (name !== null) assertSingleLine_(name, 'name');

  return { to: to, subject: req.subject, html: html, text: text, replyTo: replyTo, name: name };
}

// GmailApp.sendEmail は送ったメッセージを返さない。下書きを作って send() すると GmailMessage が返り、messageId を取れる。
function sendMail_(mail) {
  var options = {};
  var from = fromAddress_();
  if (from) options.from = from;
  if (mail.name) options.name = mail.name;
  if (mail.html) options.htmlBody = mail.html;
  if (mail.replyTo) options.replyTo = mail.replyTo;
  var draft = GmailApp.createDraft(mail.to, mail.subject, mail.text || '', options);
  var message = draft.send();
  return { messageId: message.getId(), from: message.getFrom() };
}

function json_(obj) {
  return ContentService.createTextOutput(JSON.stringify(obj))
    .setMimeType(ContentService.MimeType.JSON);
}

// デプロイの前にエディタから1回実行し、Gmail の権限を許可する。Web アプリはここで許可した権限で動く。
function authorize() {
  expectedToken_();
  if (allowedRecipients_().length === 0) {
    throw new Error('ALLOWED_TO is not set');
  }
  var aliases = GmailApp.getAliases();
  var from = fromAddress_();
  if (from === null) {
    console.log('ok: FROM is not set, so mail is sent from the address of this account');
    return;
  }
  var found = aliases.some(function (a) { return a.toLowerCase() === from.toLowerCase(); });
  if (!found) {
    throw new Error('FROM (' + from + ') is not a send-as alias of this account. aliases: ' + JSON.stringify(aliases));
  }
  console.log('ok: mail is sent from ' + from);
}
