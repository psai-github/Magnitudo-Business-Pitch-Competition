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
