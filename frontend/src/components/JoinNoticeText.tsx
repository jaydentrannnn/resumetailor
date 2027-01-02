/** What a person accepts before their work is kept on somebody else's server. */
export function JoinNoticeText() {
  return (
    <div className="space-y-4 text-sm leading-relaxed text-ink-2">
      <p>
        The person who invited you runs this server. They can open your resumes and applications.
        Each time they do, the server records it.
      </p>
      <p>
        The admin page doesn’t show them your email text or passwords. They own the computer, so
        they could still read anything stored on it.
      </p>
      <p>
        If you leave, the server deletes your keys right away and keeps your work for one year
        before deleting it. Backups made before then keep everything for about four more weeks.
      </p>
    </div>
  );
}
