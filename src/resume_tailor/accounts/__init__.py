"""Who uses a home server, and how their data stays apart.

Only a server (`config.is_server`) has accounts. A desktop has one user and no login, and
there `acting_as(None)` does nothing and `everyone()` is that one user.

- `store`: people and their sign-ins, in one small database no request can reach.
- `acting`: `acting_as(person)` binds a person before anything reads their files.
- `fence`: a second check, under everything, that refuses another person's files.
- ``python -m resume_tailor.accounts``: add people and make sign-ins from the server's
  own terminal (`deploy/README.md`).

The rule for new code on a server: a request already has its person. A thread, a timer or
a queue has nobody, so it needs `config.carry_person`, `acting_as` or `everyone`.
"""

from __future__ import annotations

from resume_tailor.accounts.acting import acting_as, each_person, everyone, prepare

__all__ = ["acting_as", "each_person", "everyone", "prepare"]
