# One-time setup of the web app

For the person who maintains the app. The person who only makes schedules needs just
the link (step 4) and the Help tab inside the app.

Volunteer data (names, ages, phone numbers, e-mail addresses, including children's)
is processed on Google's and Streamlit's servers. Make sure your organisation agrees
before step 3.

## 1. Google service account (lets the app read and save to your sheets)

1. Open <https://console.cloud.google.com/> and create a project, for example
   `volunteer-scheduler`.
2. Under **APIs & Services > Library**, enable **Google Sheets API** and
   **Google Drive API**.
3. Under **IAM & Admin > Service Accounts**, create a service account. It needs no
   project roles.
4. Open it, go to **Keys > Add key > Create new key > JSON**. A file downloads. Treat
   it like a password and keep it out of this repository. If key creation is blocked,
   your Google account belongs to an organisation whose policy forbids it: use a
   personal Google account for the project.

## 2. Share the sheets

1. Share the **planning inputs** sheet with the service account's e-mail address
   (`...@....iam.gserviceaccount.com`) as **Editor**.
2. Share the **form responses** file with it as **Viewer**.
3. Share both with the person who makes schedules as **Editor**.
4. Turn off "anyone with the link" on both. The command line `python run.py --refresh`
   needs link sharing, so after this use the app, or place CSV exports in `data/`.

The planning sheet must be a real Google Sheet (not an uploaded `.xlsx`), because the
app saves to it. The form responses file may be either. The app creates the
**Pair fixes** and **App settings** tabs the first time something is saved.

## 3. Deploy on Streamlit Community Cloud (free)

1. Push this repository to GitHub.
2. Sign in at <https://share.streamlit.io/> with GitHub and choose **Create app**.
3. Pick the repository and branch, set the main file to `app.py`, and under
   **Advanced settings** choose Python **3.13**.
4. In the same panel, paste your filled-in version of
   [`.streamlit/secrets.example.toml`](../.streamlit/secrets.example.toml) into
   **Secrets**. Copy the values from the JSON key file; keep the `\n` sequences in
   `private_key` and keep it on one line.
5. Deploy.

## 4. Restrict who can open it (do this immediately)

**An app deployed from a public repository is public by default**, and anyone with the
link could see volunteers' contact details.

1. Open the app's **Settings > Sharing**.
2. Under "Who can view this app", choose **Only specific people can view this app**.
3. Invite the e-mail address of each person who should have access.
4. Check it: open the link in a private browser window. You must be asked to sign in.

A free account allows one private app. See the
[Streamlit sharing documentation](https://docs.streamlit.io/deploy/streamlit-community-cloud/share-your-app).

## 5. First check

Press **Update schedule**, then save one pair on the **Fix pairs** tab and confirm that
the **Pair fixes** tab appears in the planning sheet.

## Good to know

- The app goes to sleep after a period without visitors. Press the button on the sleep
  screen to wake it.
- Changes pushed to the deployed branch update the app automatically.

## Running on your own computer

```
pip install -r requirements.txt
streamlit run app.py
```

It uses `.streamlit/secrets.toml` if present, otherwise the sheet IDs in
`scheduling/local_secrets.py` (read-only), otherwise the CSV files in `data/`.
