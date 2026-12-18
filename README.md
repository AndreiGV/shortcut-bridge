# Shortcut Bridge

A self-hosted IFTTT replacement: trigger Alexa Routines from Siri Shortcuts.

```
Siri Shortcut ──HTTPS──▶ AWS Lambda ──ChangeReport──▶ virtual Alexa contact sensor ──▶ Alexa Routine
```

- A private Alexa Smart Home skill creates one virtual contact sensor per trigger
  (e.g. **Trigger goodnight**).
- The same Lambda exposes a Function URL. A Shortcut POSTs to `/<trigger>` with an
  `X-Shortcut-Key` header; the sensor "opens" for a few seconds, then closes.
- An Alexa Routine set to *When Trigger goodnight opens* does the rest.

No third-party services, no extra Python packages. Runs inside the AWS free tier.

## Files

| File | Purpose |
|---|---|
| [`lambda_function.py`](lambda_function.py) | The whole bridge (Alexa skill backend + webhook) |
| [`SETUP.md`](SETUP.md) | Step-by-step setup: AWS, Alexa skill, Routine, Siri Shortcut, troubleshooting |

## Quick use

```powershell
Invoke-RestMethod -Method Post -Uri "https://<your-function-url>/goodnight" -Headers @{ "X-Shortcut-Key" = "<secret>" }
```

Never commit your webhook secret or Alexa client secret: they live only in Lambda environment variables.
