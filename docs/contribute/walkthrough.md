# Simulated walkthrough, December 22, 2026

This is a desk check of both [paths](README.md), not a beginner trial.
I followed the instructions from a fresh setup on paper for Windows,
macOS and Linux. I compared the steps with the panel, launchers, forms,
tests and supplied product documentation. No person tried the guide.
No installer, hosted service, real account, upload or review was exercised.
The time estimates are budgets, not measurements.

## What a new contributor needs

Everyone testing needs a browser, an account at the provider and an
already read document. Posting needs a GitHub account. Requesting alone
takes no installs or commands. The sources for the desktop paths and
plans are beside the [recommended steps](README.md#build-it-with-your-ai-assistant)
and [alternatives](alternatives.md), last verified 2026-12-21.

| Path | Windows | Mac | Linux |
| --- | --- | --- | --- |
| Record and test | PaperPull installer and Edge or Chrome. No terminal. | Matching disk image and Chrome or Edge. No terminal. | Browser, Git, Python and venv. Clone, change folder, list files, run setup and launch the panel. Five commands, then Ctrl+C to stop. |
| Build locally | GitHub Desktop, ChatGPT desktop or Claude desktop, Python and Git if missing. Check launcher permissions before committing. | Same installs. Check the Git installation prompt and the downloaded folder. | Git, Python with venv, GitHub CLI and a local assistant if available. Browser sign-in with `gh auth login`, clone the fork, `cd paperpull`, `ls`. Four starting commands after installation. |
| Free chat with manual edits | Use PowerShell in the downloaded folder, `dir` and `.\setup-all.bat`. | Use Terminal, `cd` with the folder, `ls` and `./setup-all.command`. | Same four starting commands as building locally, then `git switch -c add-<provider>` and `./setup-all.command`. |

For a local build, also allow for a browser, a test browser and the
packages installed by setup. The local assistant can handle commands
with approval. Allow for manual steps wherever permissions or privacy
prevent this. In particular the private pilot can require five local
commands after configuration, for login, discovery, a pilot, verification
and a repeat. Manual chat also needs a text editor, a checkpoint folder,
the generator command, edits, checks and repeats, staging, a commit and a
version check. Linux adds an approved push. The number of edits, tests
and retries depends on the site. A helper may have to finish them.

## Where the walkthrough stopped and what changed

These checks apply on all three systems unless a row names one. The
numbers follow the [guide](README.md).

| Step | Where someone would have to guess | Change or recovery |
| --- | --- | --- |
| Help 1 and 2 | Similar names, another country or a missing provider. How can I record a site that isn't listed? | Check the country, issues and #1. Request a first shell and wait. Offer to test on an existing issue. |
| Help 3 and 4 | No account, two forms, uncertain category or no test result yet. | Link account creation and the request form. Explain the public title, Other, optional results and how to save the issue number. Keep notes if posting fails. |
| Help 5, install | Wrong Mac image, Windows warning, Linux without an installer or an existing folder. | Match the chip, stop at warnings, give Linux commands and a panel address. Preserve existing installations. Report the step that stopped. |
| Help 5, setup | Demo screen, wrong provider, no download button. | Leave the sample, choose a private folder, check the country and look under Not started. Explain Not built yet. |
| Help 5, sign-in | A normal sign-in can lead straight to a download. Record may have no proof of sign-in. | Use More, Get help, Open sign-in window. Check the site and finish security checks personally before starting Record. |
| Help 5, recording | Which window, which document, what if it logs out or Stop stalls? | Go back to the provider, record one familiar trip, avoid unread messages, stop at prompts, retry Stop and wait for the save location. |
| Help 6 | What could the recording still show? | Check for your name, account numbers, addresses or amounts. Remove or hide anything private, then attach the recording to the provider's issue. Say which step stopped if recording failed. |
| Help 7 | No way to tell if the build worked. | Confirm the offered version, try the newest few, open them, compare account, dates and gaps, repeat and report skips. Wait for a maintainer on a mismatch. |
| Build 1 and 2 | Duplicating a claim, unfamiliar fork or old copy. | Use the build form, link the request, check the owner and get help updating an old fork. |
| Build 3 and 4 | Which copy will be changed? | Download the fork into a new folder away from the archive. Check for README.md and apps. On Linux use the fork address and stop if browser sign-in isn't offered. |
| Build 5 and 6 | Missing Git or Python, read-only chat, unexpected billing or permission. | Check dependencies and plan, choose the local folder and ask before granting access. Fall back to manual work or testing. Never supply a key. |
| Build 7 | No idea what to paste, what to choose or how to read errors. | Five blanks, a branch check, a private checkpoint and one visible question at a time. Unknown answers are allowed. The assistant selects the example and checks. |
| Build 8 | A shell looks finished, observations disagree, a limit interrupts work or a sample is wrong. | Stop at a refusal, preserve observations, resume from the same folder. Require proof and a supervised sample before reporting success. |
| Manual 1 through 8 | Wrong terminal, hidden folder, changed text or a large patch. | Check the directory listing, ask for one exact line or edit, verify the progress file stays private. Stop for maintainer help if the change can't be checked. |
| Send 1 and 2 | Personal email, private files, missing launcher permissions, uncertain revision or wrong destination. | Review the author and named files, check permissions, test the saved version and compare the SHA on the fork. Stop on any difference. |
| Send 3 and 4 | A draft might seem private. Review comments may require code changes. | Review the public draft and destination in the browser. If draft is missing, ask on the issue. Retest approved changes and look for the new SHA. Leave review and merging to maintainers. |

## What was exercised locally

I ran the [invented Cedar Harbor example](decision-guide.md#for-the-assistant)
in a temporary checkout. One invocation wrote 13 app files totaling 1,900
lines, two table rows, one panel card, five entries in existing test lists
and one ignored reading guide. It chose port 9347 in that copy. Three
pattern entries and three Marcus files covered the supplied observations.
All 35 generated tests, 22 focused core checks and 11 panel registration
checks passed. No site was contacted.

The generator handles naming, settings, launchers, registration, refusal
paths and synthetic tests. It does not establish which hosts are genuine,
the meaning of a control, list completeness, identity, delivery or repeat
behavior. Those need observations, implementation and review. Shared
portal branding cannot settle any of them. A maintainer needs to review
any change to the starter source, resolve conflicting claims or unsupported
setups, review safety and run final checks on the combined work.

## Still to verify in a real walkthrough

- Check [issue #1](https://github.com/rheeloaded/paperpull/issues/1) against
  both routes. Its text was unavailable offline. Check that it explains
  how to review a recording before attaching it.
- Try fresh installs and the exact controls on each system, including Mac
  chip selection, Windows permissions, Git availability, Linux packages,
  browser sign-in, author privacy, the fork destination and draft option.
- Check current plan availability, free rollout and actual limits. Try
  resuming from the file with a new session. The path assumes no saved chat.
- Before simplifying the route, verify in-app cloning, authentication,
  local draft creation and review updates. No step requires an assistant's
  browser, cloud permissions, Windows command-line assistant installer or
  an automatic refresh of a review.
- Watch a first-time contributor do the request and a supervised sample
  with a safe example. Record which steps need help and how long they
  take without collecting their screen or private details.
