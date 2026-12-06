// Your GitHub accounts and their switched-on repositories as the agent page judges GitHub grants against them:
// GET /github/repos, your session (every account; each repository with who can read it as loam last checked).

import { api } from './api';
import type { GitHubAccount, GitHubRepo } from './agents';

class GitHub {
  accounts = $state<GitHubAccount[]>([]);
  repos = $state<GitHubRepo[]>([]);

  async load() {
    const r = await api.get<{ accounts: GitHubAccount[]; repos: GitHubRepo[] }>('/github/repos');
    this.accounts = r.accounts;
    this.repos = r.repos;
  }
}

export const github = new GitHub();
