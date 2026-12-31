# Magnitudo Pitch Competition

A simple, image-free local website. The existing Flask app serves the page; there is no hosting configuration or external front-end dependency.

## Run locally

```sh
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
python app.py
```

Open the local address printed by Flask. The page is in `templates/index.html` and its styling is in `static/styles.css`.

## Verification emails on Render

Render's free web services block outbound SMTP ports 25, 465 and 587. Use
Brevo's transactional email HTTPS API instead (port 443). In the Render
service's Environment settings, set:

```dotenv
EMAIL_PROVIDER=brevo
BREVO_API_KEY=<Brevo transactional API key>
BREVO_SENDER_EMAIL=<verified sender email in Brevo>
BREVO_SENDER_NAME=Magnitudo
```

Use a verified sender, preferably on a domain you own and have authenticated
in Brevo. If Brevo rejects requests from Render's outbound IP, authorize that
IP in Brevo's security settings. Keep keys in environment variables, never in
the repository. The existing SMTP settings can remain for local use; set
`EMAIL_PROVIDER=smtp` locally to select them explicitly. SMTP uses verified TLS
(STARTTLS, or implicit TLS on port 465).

After redeployment, try signup with your own email. Render logs report Brevo
API failures and accepted message IDs. Check Brevo's Transactional > Logs for
delivery status: API acceptance does not guarantee inbox delivery. A failed
send no longer creates a Firebase Auth user. Previously disabled, unverified
users with matching pending signup records can request a fresh code and finish
signup; accounts without those records require manual review. Resends have a
30-second cooldown, codes expire in 10 minutes, and each code allows five
incorrect attempts.

## Signup regression tests

```sh
python -B -m unittest discover -s tests -v
```

These tests mock Firebase and email delivery, so they do not touch live user
accounts or send real emails.
