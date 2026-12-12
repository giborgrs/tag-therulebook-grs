# Team repository

This repository holds the team's agent. The Agent Battleground IDE created it at
boot; the workshop's Work as a team page explains the flow in full.

In the shared Cloud IDE:

- `~/environment/shared` is this repository on the branch `main`. One person, the
  integrator, merges here and runs `agentcore deploy` from the agent folder here:
  one deploy at a time, announced to the team.
- `~/environment/member-1` to `member-5` are worktrees of this repository, one per
  person, on the branches `member-1` to `member-5`. Work and commit in your own
  folder; the integrator merges your branch into `main`; run `git merge main` in
  your folder after each merge announcement.
- Set your Git identity once per folder: `git_identity "<Your Name>" "<you@example.com>"`.
  A commit without one is refused.
- `AGENTS.md` and `CLAUDE.md` are the guidance files for coding assistants; start
  your assistant inside your own folder so it reads them.
- Deploy only from `shared/`: `agentcore deploy` in a member folder refuses the
  shared project. Test your changes with a separate project named `<Block>Test<N>`
  (never tagged); the `.gitignore` keeps `*Test[1-5]/` out of this repository.
- Keep secrets out of the repository: `.env` files are ignored.

On a laptop: `pip install git-remote-codecommit`, then `git clone <origin URL>`;
the URL is `git -C ~/environment/shared remote get-url origin` in the IDE.
