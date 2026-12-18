# Shortcut Bridge: setup guide

**How it works:** a Siri Shortcut calls a private URL → an AWS Lambda function "opens" a virtual
contact sensor (e.g. **Trigger goodnight**) that your own Alexa skill created → an Alexa Routine
watching that sensor runs. After a few seconds the sensor closes again, ready for next time.

Total time: about 30–45 minutes, once. Running cost: within the AWS free tier for personal use.

---

## 0. Accounts you need

| Account | Where | Notes |
|---|---|---|
| Amazon Developer | developer.amazon.com | Sign in with the **same Amazon account your Echo uses**. Free. |
| AWS | aws.amazon.com | Needs a card on file. This bridge stays well inside the free tier. |

Pick the AWS region that matches your Alexa account's region (this is required for Smart Home skills):

| Your Alexa country | AWS region | `ALEXA_REGION` |
|---|---|---|
| US, Canada, Brazil, Mexico | **us-east-1** (N. Virginia) | `NA` |
| UK, Germany, France, Italy, Spain, India | **eu-west-1** (Ireland) | `EU` |
| Japan, Australia | **us-west-2** (Oregon) | `FE` |

Make a webhook secret now (PowerShell) and keep it somewhere safe:

```powershell
$b = New-Object byte[] 32; [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($b); -join ($b | ForEach-Object { $_.ToString('x2') })
```

---

## 1. DynamoDB table (stores the Alexa tokens)

AWS console → **DynamoDB** → Create table
- Table name: `shortcut-bridge`
- Partition key: `pk` (String)
- Everything else default → Create

Copy the table's **ARN** (Table → General information).

## 2. Lambda function

AWS console → **Lambda** → Create function
- Author from scratch, name `shortcut-bridge`, runtime **Python 3.13**
- Create

Then:
1. **Code** tab: replace `lambda_function.py` with the file from this folder → **Deploy**.
2. **Configuration → General configuration** → Edit → Timeout **15 sec**.
3. **Configuration → Environment variables** → add:

   | Key | Value |
   |---|---|
   | `TRIGGERS` | e.g. `goodnight,movie time,leaving home` |
   | `WEBHOOK_SECRET` | the secret you generated |
   | `TABLE_NAME` | `shortcut-bridge` |
   | `ALEXA_REGION` | `NA`, `EU` or `FE` |
   | `ALEXA_CLIENT_ID` | (fill in at step 4.4) |
   | `ALEXA_CLIENT_SECRET` | (fill in at step 4.4) |

4. **Configuration → Permissions** → click the role name → Add permissions → Create inline policy →
   JSON, paste (use your table ARN), name it `shortcut-bridge-table`:

   ```json
   {
     "Version": "2012-10-17",
     "Statement": [{
       "Effect": "Allow",
       "Action": ["dynamodb:GetItem", "dynamodb:PutItem"],
       "Resource": "arn:aws:dynamodb:REGION:ACCOUNT:table/shortcut-bridge"
     }]
   }
   ```

5. **Configuration → Function URL** → Create → Auth type **NONE** → Save.
   Copy the URL (`https://xxxx.lambda-url.<region>.on.aws/`). The secret header is what protects it.
6. Copy the function **ARN** (top right of the function page).

## 3. Login with Amazon security profile (for account linking)

developer.amazon.com → your name → **Settings → Security Profiles** (or "Login with Amazon")
→ Create a New Security Profile: name `Shortcut Bridge`, any description, a privacy URL (any page
you own, e.g. `https://example.com/privacy`, is fine for a private skill).

Open it → **Web Settings** → copy **Client ID** and **Client Secret**. (Allowed Return URLs come in step 4.3.)

## 4. The Alexa Smart Home skill

developer.amazon.com → **Alexa Skills Kit → Console** → Create Skill
- Name `Shortcut Bridge`, locale = your Alexa locale
- Experience: **Smart Home**, backend: **Provision your own** → Create

1. **Smart Home** page: copy the **Skill ID**. Paste the Lambda ARN into *Default endpoint* → Save.
2. Back in Lambda → **Add trigger** → *Alexa* → **Alexa Smart Home** → paste the Skill ID → Add.
3. Skill → **Account Linking**:
   - Authorization Grant Type: **Auth Code Grant**
   - Web Authorization URI: `https://www.amazon.com/ap/oa`
   - Access Token URI: `https://api.amazon.com/auth/o2/token`
   - Client ID / Secret: from the security profile in step 3
   - Client Authentication Scheme: **HTTP Basic**
   - Scope: `profile:user_id`
   - Save. Copy the **Alexa Redirect URLs** shown at the bottom (usually 3) and paste each one into
     the security profile's **Web Settings → Allowed Return URLs** → Save there too.
4. Skill → **Permissions** → turn on **Send Alexa Events** → copy the **Alexa Client ID** and
   **Alexa Client Secret** → put them in the Lambda env vars `ALEXA_CLIENT_ID` / `ALEXA_CLIENT_SECRET` → Save.

> Order matters: turn on *Send Alexa Events* **before** enabling the skill in step 5. If you enabled
> it earlier, disable the skill in the Alexa app and enable it again.

## 5. Enable it in the Alexa app

Alexa app → More → **Skills & Games** → Your Skills → **Dev** tab → Shortcut Bridge → **Enable** →
sign in with Amazon → allow. Then let it **Discover devices**.

You should now see devices named **Trigger goodnight**, **Trigger movie time**, … (contact sensors).

## 6. Test from your PC

Replace the URL and secret:

```powershell
Invoke-RestMethod -Method Post -Uri "https://xxxx.lambda-url.us-east-1.on.aws/" -Headers @{ "X-Shortcut-Key" = "YOUR_SECRET" }
```

Expected: `ok: True`, your trigger list, and `alexa_linked: True`. Then fire one:

```powershell
Invoke-RestMethod -Method Post -Uri "https://xxxx.lambda-url.us-east-1.on.aws/goodnight" -Headers @{ "X-Shortcut-Key" = "YOUR_SECRET" }
```

In the Alexa app, the sensor's history should show *Open* then *Closed*.

## 7. Build the Alexa Routine

Alexa app → More → **Routines** → + →
- *When this happens* → **Smart Home** → **Trigger goodnight** → **Opens**
- *Add action* → whatever you want (lights off, play music, announcements…)
- *From* → pick an Echo (needed for speech/music actions) → Save

## 8. Build the Siri Shortcut

Shortcuts app on iPhone → + → **Add Action** → **Get Contents of URL**
- URL: `https://xxxx.lambda-url.<region>.on.aws/goodnight`
- Tap the arrow: Method **POST**, Headers → add `X-Shortcut-Key` = your secret
- Name the shortcut what you'll say: "Goodnight" → "Hey Siri, Goodnight".

Trigger names with spaces work as URL paths with dashes: `movie time` → `/movie-time`.
You can also use one Shortcut with a JSON body `{"trigger": "movie time"}` posted to the root URL.

Shortcut automations (Personal Automation: arrive/leave, NFC tag, CarPlay, alarm…) can run the same
shortcut, which gives you IFTTT-style location/time triggers without IFTTT.

---

## Adding or renaming triggers

Edit `TRIGGERS` in Lambda → Save → say "Alexa, discover devices". Remove old ones in the Alexa app.

## Troubleshooting

Lambda → **Monitor → View CloudWatch logs** shows every directive and every call to Alexa.

| Symptom | Fix |
|---|---|
| `401 bad or missing X-Shortcut-Key` | Header name/secret mismatch in the Shortcut. |
| `Alexa not linked yet` | AcceptGrant never arrived: check step 4.4, then disable and re-enable the skill. |
| `Login with Amazon 400/401` | `ALEXA_CLIENT_ID`/`SECRET` are the security-profile ones; they must be the **Permissions → Send Alexa Events** ones. |
| `Alexa Event Gateway 403` | Wrong `ALEXA_REGION`, or the skill was enabled before *Send Alexa Events* was on. |
| Linking fails in the Alexa app | Redirect URLs not added to the security profile's Allowed Return URLs. |
| No devices discovered | Lambda trigger missing the Skill ID, or wrong AWS region for your Alexa country. |
| Routine doesn't fire but sensor shows Open | Routine must be "Opens", not "Closes"; try `RESET_SECONDS` = 5. |
