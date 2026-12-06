# Branch protection on master

`master` only accepts changes whose GitHub Actions checks `pytest (3.11)` and `pytest (3.14)` have passed. The jobs are defined in `.github/workflows/tests.yml`. The rule applies to admins too, and force-pushes and deleting the branch are blocked.

Run these commands with the GitHub CLI (`gh`), signed in as a repository admin.

## Relax: let admins bypass the checks

```sh
gh api -X DELETE repos/kostasbouros/telematicusbot/branches/master/protection/enforce_admins
```

The checks stay required for everyone else. To make admins follow the rule again:

```sh
gh api -X POST repos/kostasbouros/telematicusbot/branches/master/protection/enforce_admins
```

## Remove the protection entirely

```sh
gh api -X DELETE repos/kostasbouros/telematicusbot/branches/master/protection
```

## See the current rule

```sh
gh api repos/kostasbouros/telematicusbot/branches/master/protection
```

If you rename a job or change the Python versions in the workflow, change the required check names too. Otherwise `master` keeps waiting for checks that never run, and nothing can merge.
