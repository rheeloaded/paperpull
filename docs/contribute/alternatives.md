# Other ways to build

Start with the [same checks and claim](README.md#build-it-with-your-ai-assistant).
Keep the same privacy rules. Always use PaperPull on your own computer
for sign-in. No path here needs a payment for API access. If an install
or a permission is confusing, keep the folder and [ask for help](README.md#send-only-what-you-approve).
You can [record and help test](README.md#help-someone-add-it) without any coding tools.

After you record a trip to a document, open the recording and look for
your name, account numbers, addresses or amounts. PaperPull hides what
it can, but it can miss some. Remove or hide anything private. Then
attach the recording to the provider's issue on GitHub. A sentence about
what you clicked helps too. Never paste a recording, log or support file
into an online chat unless you've checked what it contains.

## Claude Pro

On Windows or Mac follow steps 1 through 5 in the guide. In place of step 6,
install [Claude desktop](https://code.claude.com/docs/en/desktop-quickstart).
Sign in with Pro ($20 monthly). Choose **Code**, **Local**, **Open folder**
and the folder you downloaded. Use **Manual** to review edits and commands.
Expect a request for permission before work starts. If Code is missing,
check the plan. The free chat connection to GitHub can only read.
[Pricing](https://claude.com/pricing) · [Setup](https://code.claude.com/docs/en/setup) ·
[Connector](https://claude.com/docs/connectors/github) (last verified 2026-12-21).

Return to step 7. Claude Code can edit and run tests. You check the sample,
review files and submit through Desktop and the website. If asked for a key
or credits, stop. Check for any existing API billing setup with someone you
trust. Chat and coding share five-hour and weekly limits. Wait for the reset,
then use [Resume](prompt.md#resume). Review what the service may use before
sharing. [Limits and billing](https://support.claude.com/en/articles/11145838-using-claude-code-with-your-pro-or-max-plan) ·
[Data controls](https://privacy.claude.com/en/articles/10023580-is-my-data-used-for-model-training)
(last verified 2026-12-21).

## Free account

If your free ChatGPT account offers local Codex, use the main guide. Access
is rolling out and limits vary. No cloud task is needed. Plus also has
five-hour and weekly limits. Wait at the limit or switch to manual work.
[Plans](https://learn.chatgpt.com/docs/pricing) ·
[Limits](https://help.openai.com/en/articles/11369540-using-codex-with-your-chatgpt-plan)
(last verified 2026-12-21).

**With ordinary chat only**, allow extra time. Use steps 1 through 5 on
Windows or Mac, or the Linux instructions below. Chat can suggest edits,
commands and the description. You make the changes and run the checks.
A [GitHub connection in ChatGPT](https://help.openai.com/en/articles/11145903-connecting-github-to-chatgpt)
or [Claude](https://claude.com/docs/connectors/github) by itself gives read
access only (last verified 2026-12-21).

1. In your local copy, open a terminal, a window for running one line at
   a time. Windows, open the folder in File Explorer, type `powershell`
   in the address bar and press Enter. Mac, open Terminal, type `cd `
   including a space, drag the folder in and press Return. Linux, use the
   terminal from the next section. Type `dir` on Windows or `ls` elsewhere.
   Look for `README.md` and `apps`. If missing, reopen the correct folder.
2. Paste the [prompt](prompt.md) and say “Manual mode.” If it can't read a
   public file, copy just the requested public section from the project on
   GitHub. Expect one short instruction. Ask for a smaller step if needed.
3. Make the branch the assistant names. On Windows or Mac use Desktop's
   branch control. Check the name appears before editing. [Desktop guide](https://docs.github.com/en/desktop/overview/getting-started-with-github-desktop)
   (last verified 2026-12-21). Ask for help if the controls differ.
4. Ask chat for the exact steps to create a private progress file in
   `.paperpull-contrib/checkpoint.md` inside the downloaded folder.
   Make sure it stays off the list of changes to send. Stop if it appears.
   Save each short update there as plain text. To resume, give chat
   only the reviewed, safe summary and the [resume prompt](prompt.md#resume).
5. Run `.\setup-all.bat` on Windows or `./setup-all.command` on Mac or
   Linux. Wait for **All set**. Keep the window. If setup stops, name
   just the step in chat.
6. Have chat supply the exact next line for your system and explain
   what it will do. Run it only if you understand its effect. Expect
   the starter to say **Not built**. Never run downloaded code from
   an issue or paste a long script. Pass back only a safe description
   of the result, such as “three passed, one failed.”
7. For edits, ask for the exact file, text to find and short replacement.
   Open the file with a plain text editor, find the text once and save in
   place. If the text differs, the name changes or the edit is large,
   stop. Have chat prepare the help request. A maintainer may need to
   finish the code or run the tests.
8. Return to step 8 of the [main guide](README.md#build-it-with-your-ai-assistant).
   Ask for the sample check and help reviewing the files before submission.
   If you can't check what would be public, stop at the issue.

## Linux

For **testing only**, get a fresh copy of the project. In a terminal
in your home folder with Git, Python 3.11 or newer and its venv package
installed, run each line separately. Use your system's software manager
or ask for setup help if anything is missing. Stop if the destination
already exists. Keep your existing copy.

1. `git clone https://github.com/rheeloaded/paperpull.git` should make a
   folder named paperpull. [Downloading a copy](https://docs.github.com/en/get-started/quickstart/fork-a-repo) (last verified 2026-12-21).
2. `cd paperpull` puts you in that folder. Use `ls` to check for `apps`.
3. `./setup-all.command` should end with **All set**. If it doesn't,
   report the setup step and your Linux version.
4. Follow the [Mac or Linux checkout launch step](assistant.md#run-the-checkout-panel)
   to keep settings and apps separate from your usual installation.
   Leave the terminal open. Continue at [Add the provider](../testing-a-provider.md#add-the-provider).
   If the panel doesn't open, stop and report the step. Press Ctrl+C
   in the terminal when finished.

For **building**, GitHub Desktop has no official Linux build. Start at
steps 1 and 2 of the [main guide](README.md#build-it-with-your-ai-assistant).
Use the [GitHub CLI installation guide](https://github.com/cli/cli/blob/trunk/docs/install_linux.md)
for your system or ask for help installing Git and GitHub CLI. Run
`gh auth login`. Use GitHub.com, HTTPS and browser sign-in if offered.
If there's no browser option, stop and ask for help. Never send a key
or code to chat. [Desktop platforms](https://docs.github.com/en/desktop/installing-and-authenticating-to-github-desktop/installing-github-desktop) ·
[Account safety](https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/managing-your-personal-access-tokens) (last verified 2026-12-21).

1. In the testing steps above replace the first line with
   `git clone https://github.com/YOUR-USERNAME/paperpull.git` using
   your username. Do step 2. [Fork guide](https://docs.github.com/en/get-started/quickstart/fork-a-repo)
   (last verified 2026-12-21).
2. Use [ChatGPT desktop](https://learn.chatgpt.com/docs/app) if available
   or the [manual path](#free-account). With a local assistant, return to
   step 6 in the main guide and let it do setup and tests. If using chat
   only, run `git switch -c add-<provider>` for the branch in manual step 3.
   Replace `<provider>` in both commands with the short name the assistant
   gives you, as in `add-cedarharbor`.
   [Local commands](https://learn.chatgpt.com/docs/environments/local-environment)
   (last verified 2026-12-21).
3. Have the assistant check the destination, prepare the commit and
   explain each command for approval. For manual work it must name the
   exact files and supply each line. After review and approval upload
   the manual branch with `git push -u origin add-<provider>`. If asked for
   a password or token, cancel and ask for sign-in help.
4. On the original project's Pull requests page choose **New pull request**
   and compare across forks. Select your fork and branch. Check the
   version and [finish in the browser](README.md#send-only-what-you-approve)
   starting at the draft step. [Drafts from forks](https://docs.github.com/en/pull-requests/collaborating-with-pull-requests/proposing-changes-to-your-work-with-pull-requests/creating-a-pull-request-from-a-fork)
   (last verified 2026-12-21).
