# Publish Sofozit on GitHub

GitHub CLI is not installed in the current environment, so create the remote repository in your GitHub account and push this project from a terminal.

## 1. Create the GitHub repository

On GitHub, create a new repository named **sofozit**. Leave it empty: do not initialize it with a README, license, or `.gitignore`, since those files are already managed in this project.

## 2. Push this project

From the project directory, replace `<YOUR_GITHUB_USERNAME>` with your GitHub username and run:

```sh
git init
git add .
git commit -m "Initial Sofozit compiler"
git branch -M main
git remote add origin https://github.com/<YOUR_GITHUB_USERNAME>/sofozit.git
git push -u origin main
```

GitHub may prompt you to authenticate. Use GitHub's browser-based sign-in or a configured credential manager; account passwords are not accepted for HTTPS Git pushes.

## Verify

Open `https://github.com/<YOUR_GITHUB_USERNAME>/sofozit` and check that `README.md`, `sof_backend.py`, the `examples/`, and `tests/` directories are present.
