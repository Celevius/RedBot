### Changed
- **README: updates are installed by hand** (Dominik): the Windows setup now installs only the health alerts
  (`install-host-tasks.ps1 -NoAutoUpdate`) and shows the manual update steps (`git pull` + `docker-deploy.ps1`).
  The auto-updater is still documented as optional.
