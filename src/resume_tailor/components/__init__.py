"""Large optional parts the app downloads for itself, so the installer stays small.

`download` fetches one file and checks its fingerprint, `manager` runs one download at a
time per part and keeps its progress, and each part says how to unpack and test itself:
`libreoffice` (makes PDFs where Word is missing), `vertex` (Google Cloud). A home server has
none: its image already holds what it needs.
"""
