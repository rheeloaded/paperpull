# Help PaperPull support your bank, store, or service.

A provider is the company that has your documents. The first path is
the easiest. You can switch to it any time.

**Both paths are public once you post.** Never share passwords, codes,
tokens (keys to an account), browser data, account details, signed-in
addresses, documents, screenshots, raw recordings or logs. Check and
approve anything you share first. Never paste a recording, log or support
file into an online chat unless you've checked what it contains.

## Help someone add it

**Allow about 20 minutes**, then a few minutes per test. You'll need
PaperPull, Edge or Chrome and your own sign-in with a document you can
open. No programming or subscription needed. Requesting alone needs
no installation. Volunteers build and review the app, so there may be a wait.

1. Look up the company and country in [Providers](../../PROVIDERS.md).
   Missing? You'll need a first version before recording.
2. Search [Issues](https://github.com/rheeloaded/paperpull/issues), the
   public conversations about PaperPull. Check [#1](https://github.com/rheeloaded/paperpull/issues/1)
   too. If someone is building it, offer to test on their issue after
   signing in. Keep the issue number.
3. To post, [create a free GitHub account](https://docs.github.com/en/get-started/start-your-journey/creating-an-account-on-github)
   and sign in (last verified 2026-12-21). If that fails, keep notes locally.
4. If nobody has asked, open [Request a provider](https://github.com/rheeloaded/paperpull/issues/new?template=provider-request.yml).
   Replace the sample title. Give the company, country and document kinds. Choose **Other** if
   unsure. Review, submit and save the numbered page. No form? Use
   [New issue](https://github.com/rheeloaded/paperpull/issues/new/choose).
5. Once it's available, follow [Install PaperPull](../testing-a-provider.md#install-paperpull)
   through **Stop recording**. On [Linux](alternatives.md#linux) start
   with the source instructions. Sign in yourself through **Get help**.
   Record one safe trip to a document you've already read. Stop if unsure.
6. [Open the recording](../testing-a-provider.md#check-the-recording) and
   look for your name, account numbers, addresses or amounts. PaperPull
   hides what it can, but it can miss some. Remove or hide anything private.
   Then attach the recording to the provider's issue on GitHub. A sentence
   about what you clicked helps too. “Bills, choose a year, Download PDF,
   another tab opens.” If recording failed, say which step stopped.
7. When the maintainer offers a build, [check a small sample](../testing-a-provider.md#what-happens-next).
   Report what worked and what's missing. If it still says **Not built
   yet**, report the version and wait.

## Build it with your AI assistant

**Budget a few evenings.** You'll need the same provider access, a GitHub
account and a fresh folder for the code, separate from your archive.
Use your account, with no API key or extra billing. [Free, Claude and Linux paths](alternatives.md)
are available.

**Recommended for Windows and Mac**. Use GitHub Desktop for downloads
and uploads. Use Codex in ChatGPT desktop on Plus ($20 a month) for
local edits and tests. The GitHub connection in ordinary chat can only
read. Treat anything the assistant sees as shared with the service.
[Desktop][desktop] · [Plans](https://learn.chatgpt.com/docs/pricing) · [Billing][plan] ·
[Local work](https://learn.chatgpt.com/docs/environments/local-environment) ·
[Connector](https://help.openai.com/en/articles/11145903-connecting-github-to-chatgpt) ·
[Data controls](https://help.openai.com/en/articles/5722486-how-your-data-is-used-to-improve-model-performance)
(last verified 2026-12-21).

1. Do steps 1 through 3 above. If unclaimed, open
   [I'll build a provider](https://github.com/rheeloaded/paperpull/issues/new?template=build-a-provider.yml).
   Replace the sample title, mention any request number and save your
   issue number. If claimed, offer to test instead.
2. On [PaperPull](https://github.com/rheeloaded/paperpull), choose **Fork**,
   then **Create fork** with the defaults. That's your copy on GitHub.
   Check your username comes before `/paperpull`. Already have one?
   Ask for help updating it. [Fork guide](https://docs.github.com/en/get-started/quickstart/fork-a-repo) (last verified 2026-12-21).
3. Install [GitHub Desktop](https://docs.github.com/en/desktop/installing-and-authenticating-to-github-desktop/installing-github-desktop)
   on 64-bit Windows 10 or later or macOS 12 or later. Sign in under
   Accounts as the same user. If unavailable use [alternatives](alternatives.md).
   [Desktop guide][desktop] (last verified 2026-12-21).
4. In Desktop choose **File**, **Clone Repository** to download your
   fork. Note the folder. Look for `README.md` and `apps`. Wrong owner
   or empty folder? Reopen your fork. [Desktop guide][desktop] (last verified 2026-12-21).
5. Install [Python](https://www.python.org/downloads/) 3.11 or newer to
   run PaperPull. If offered on Windows, select **Add python.exe to PATH**.
   Your assistant will check this and [help install Git](../../CONTRIBUTING.md#what-you-need),
   the program that saves changes, if missing. Stop at unexpected warnings.
6. Install [ChatGPT desktop](https://learn.chatgpt.com/docs/app) and sign
   in. Choose **Codex**, then **Add new project** and open the folder
   from step 4. Can't work there? Use [manual mode](alternatives.md#free-account).
   [Access][plan] (last verified 2026-12-21).
7. Paste the [start prompt](prompt.md) with the five blanks filled.
   Expect a folder check and a branch, a separate line of work. Approve
   only explained actions. Ask about any unexpected permission.
   [Permissions](https://learn.chatgpt.com/docs/agent-approvals-security) (last verified 2026-12-21).
8. Follow one action at a time. You handle sign-in and security checks
   in PaperPull's window. Describe what you see. Check the sample yourself.
   Stop at any mismatch. Share only a checked description in chat. Leave
   out documents, private addresses and sign-in details. Hit a limit?
   Wait, then use [Resume](prompt.md#resume)
   in the same folder. [Limits][plan] (last verified 2026-12-21).

## Send only what you approve

1. Ask for results, limits and files to send. A commit saves a version.
   Approve the assistant's local commit or select only reviewed files
   in Desktop and commit with its suggested summary. Stop for unexpected
   files or personal author details. [Desktop guide][desktop] (last verified 2026-12-21).
2. Ask for the tested SHA, the letters and numbers identifying that
   version. If unknown, ask for help before publishing. Use Desktop to
   publish the branch to **your fork**. Check the saved version there.
   [Desktop guide][desktop] · [GitHub basics][basics] (last verified 2026-12-21).
3. Use Desktop's pull request action to ask for review. On GitHub check
   your branch goes into `rheeloaded/paperpull` on `main`. Review the
   prepared description and files. In the arrow beside **Create pull
   request**, select **Create Draft Pull Request**. Submit only if ready.
   A draft is public. No draft option? Stop and ask on your issue.
   [Desktop guide][desktop] · [Drafts from forks][draft] (last verified 2026-12-21).
4. Share review comments with the assistant after checking them. Retest
   and approve any upload to that branch. Look for the new SHA before
   requesting review again. If missing, ask there. Leave merging to
   the maintainer. [Review replies][review] (last verified 2026-12-21).

**Stuck?** Keep the folder. Ask for a short help request, review it for
privacy and post it on the issue. Without an assistant, say “I got to
step ___ on ___ and expected ___. Instead I saw ___.”

[desktop]: https://docs.github.com/en/desktop/overview/getting-started-with-github-desktop
[basics]: https://docs.github.com/en/get-started/start-your-journey/hello-world
[draft]: https://docs.github.com/en/pull-requests/collaborating-with-pull-requests/proposing-changes-to-your-work-with-pull-requests/creating-a-pull-request-from-a-fork
[review]: https://docs.github.com/en/pull-requests/collaborating-with-pull-requests/reviewing-changes-in-pull-requests/incorporating-feedback-in-your-pull-request
[plan]: https://help.openai.com/en/articles/11369540-using-codex-with-your-chatgpt-plan
