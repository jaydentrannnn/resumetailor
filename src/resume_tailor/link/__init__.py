"""The link between a home server and a laptop app.

The server finds postings, tailors resumes and reads the job mail; the laptop app fills
the forms, because the student reviews each one in their own browser. Two full copies of
ResumeTailor with their own data: applications that are ready go down, postings captured
on the laptop and what became of each application go up. The laptop always makes the
call; the server never connects to a laptop.

- `models`: what goes over the wire, and the rules both sides share.
- `settings`: the laptop's saved connection and the code that sets it up.
- `server_side`: what the server's routes (`web/routes/link.py`) do.
- `client_side`: the laptop's sync loop.

No LLM calls and no passwords: the applicant profile, saved answers and site logins stay
on the laptop.
"""
