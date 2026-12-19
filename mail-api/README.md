# Mail-sending API

English | [日本語](README.ja.md)

This is the Google Apps Script web app that x-tl-digest calls to send its newsletter. Deploy it to your own Google account, and it sends mail from that account's Gmail. The web app runs as the person who deployed it, so x-tl-digest only needs its URL and a token.

## Files

| Path | Contents |
|---|---|
| `src/Code.js` | The web app |
| `src/appsscript.json` | The manifest. It sets the Gmail permission and who can reach the web app |
| `test/code.test.mjs` | Tests that check `doPost`'s input validation and response shape outside Apps Script |

## Settings

The sender address and the token are not in the code. They go in Script Properties.

| Key | Required | Contents |
|---|---|---|
| `TOKEN` | Yes | A random value that callers must present. At least 32 characters |
| `FROM` | No | The sender address: an address added under "Send mail as" in Gmail settings (Accounts and Import). When omitted, mail is sent from the address of the account that deployed the app. Leave it out to send from the account's own address |
| `SENDER_NAME` | No | The default display name of the sender. A `name` in the request takes precedence. With neither, Gmail uses the account's name |

The API has no list of allowed recipients. Once the token matches, it sends to any address. Earlier versions read an `ALLOWED_TO` property; this version ignores it, so you can delete it.

Create the token with `openssl rand -hex 32`. Put the same value in the `TOKEN` script property and on the x-tl-digest side.

## Deploying

You can deploy with clasp or with the editor alone. Either way, you set the script properties and run `authorize` in the editor.

### With clasp

1. Turn on the Google Apps Script API at https://script.google.com/home/usersettings.
2. Install clasp and log in with the account you will deploy from.

   ```sh
   npm install -g @google/clasp
   clasp login
   ```

3. Create the script from this directory and push the two files in `src/`.

   ```sh
   cd mail-api
   clasp create --type standalone --title x-tl-digest-mail-api --rootDir src
   clasp push --force
   ```

   `clasp create` writes a `.clasp.json` that holds the script ID. `mail-api/.gitignore` keeps it out of git. If `clasp create` rewrites `src/appsscript.json`, restore it with `git checkout -- src/appsscript.json` before you push. `--force` overwrites the manifest on the Apps Script side with your local `appsscript.json`.

4. Open the editor with `clasp open-script`, then follow "Setting script properties" and "Granting permission" below.
5. Deploy.

   ```sh
   clasp deploy --description "x-tl-digest mail API"
   ```

   The web app URL is `https://script.google.com/macros/s/<deployment ID>/exec`, using the deployment ID that clasp prints.

### With the editor alone

1. Create a new project at https://script.google.com.
2. In **Project Settings** on the left, select **Show "appsscript.json" manifest file in editor**.
3. In the editor, replace the contents of `appsscript.json` with `src/appsscript.json`, and the contents of the existing `.gs` file with `src/Code.js`.
4. Follow "Setting script properties" and "Granting permission" below.
5. At the top right, click **Deploy** > **New deployment**. Next to "Select type", choose **Web app**. Set it to execute as you, with access for anyone, and click **Deploy**. Copy the URL ending in `/exec` that it shows.

### Setting script properties

1. Open **Project Settings** on the left of the editor.
2. Under **Script Properties**, click **Add script property** for each key in the table above, then click **Save script properties**.

### Granting permission

Select the `authorize` function in the editor and run it. The first run asks for Gmail permission; allow it. `authorize` checks the following and, if something is wrong, stops with the reason in the execution log.

- `TOKEN` is set and has at least 32 characters.
- If `FROM` is set, it is one of this account's send-as addresses.

Run `authorize` again whenever you change `oauthScopes` in `appsscript.json`.

## Connecting x-tl-digest

1. Store the web app URL and the token on the x-tl-digest side, as described in [Sending email in the README](../README.md#sending-email).
2. Under `[mail]` in `config.toml`, list the recipients in `to`. The API sends to any address, so `to` alone decides who gets the email. The API sends to one recipient per call, so x-tl-digest calls it once for each address in `to`.

## Calling the API

POST JSON to the URL. Apps Script answers a POST with a 302, so give curl `-L` to follow the redirect. Do not add `-X POST`: it makes curl POST to the redirect target as well, which returns a 405 HTML page.

```sh
curl -sL "$URL" \
  -H 'Content-Type: application/json' \
  -d "$(jq -n --arg token "$TOKEN" '{token: $token, to: "agent@example.com", subject: "Test", text: "Hello"}')"
```

The body has these fields.

| Field | Required | Contents |
|---|---|---|
| `token` | Yes | The same value as the `TOKEN` script property |
| `to` | Yes | One email address. Any address is accepted |
| `subject` | Yes | The subject. No line breaks, up to 500 characters |
| `html` | One of the two | The HTML body |
| `text` | One of the two | The plain-text body |
| `replyTo` | No | The reply-to address |
| `name` | No | The sender's display name |

x-tl-digest sends `token`, `to`, `subject`, `html`, and `text`. It also sends `name` when `[mail] name` is set in `config.toml`.

The response is always JSON. Apps Script returns HTTP 200 even on failure, so check `ok`.

```json
{"ok": true, "messageId": "<Gmail message ID>", "from": "<sender>"}
{"ok": false, "error": "unauthorized"}
```

## Updating

When you change the code, point the existing deployment at a new version. A new deployment gets a new URL, which you would then have to store on the x-tl-digest side again.

With clasp, deploy with the deployment ID.

```sh
clasp push --force
clasp deploy --deploymentId <deployment ID> --description "<what changed>"
```

In the editor, open **Deploy** > **Manage deployments**, edit the existing deployment, choose a new version, and deploy.

## Safety rules

- Anyone can call the web app. Only the `TOKEN` check stands between a caller and a sent email, and the API sends to any address, so keep `TOKEN` secret. If it leaks, create a new one and replace it both in Script Properties and on the x-tl-digest side.
- Do not put the token in the code. If you deploy code that contains it, that version stays in the Apps Script version history.
- The sender is fixed to `FROM` or the account's address. A request cannot change it.
- `oauthScopes` contains only `https://mail.google.com/`. `GmailApp` needs it to send mail. It covers reading and writing all of Gmail.

## Tests

The tests replace `GmailApp` and the other Apps Script services with fakes and check `doPost` outside Apps Script. They use Node.js's built-in test runner, so nothing needs to be installed. Run this from the repository root.

```sh
node --test mail-api/test/code.test.mjs
```

The tests send nothing through the real Gmail. They cannot tell whether a real deployment sends mail.
