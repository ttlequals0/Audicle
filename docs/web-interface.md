# Web interface

The interface has three pages: Home for submitting, Feed for what you have, Settings for how it behaves. The UI is an installable PWA; on a phone home screen it behaves like an app. When a new version of the interface is ready, a banner offers a reload; the button waits until unsaved Settings changes are saved. A separate banner on every page except setup announces a new Audicle release: "Audicle {version} is available (release notes)." Dismiss hides it for that version in this browser, and a later release shows it. Under the Mac app, when the release has the DMG attached, the banner adds Download update and the line "Quit Audicle, then drag the new app into Applications."

## Home

Paste a URL, or switch to the File tab and drop documents.

<p align="center">
  <img src="screenshots/home-desktop.png" alt="Home, desktop" width="600">
  <img src="screenshots/home-mobile.png" alt="Home, mobile" width="190">
</p>

- The File tab takes up to 20 files per batch (PDF including scanned, DOCX, EPUB, Markdown, text, HTML, or an image). Files upload one at a time, and each becomes its own queued job. One bad file does not sink the batch. An unsupported type or an oversized file is rejected by name at selection, and a duplicate reports "already in the feed" while the rest go through. Failed rows stay in the picker with their reason so you can retry or remove them.
- Each submission picks its narration voice from the picker under the Submit button: Random (a random filled slot), Last used, or a specific slot. See [Voices and TTS](voices-and-tts.md).
- A feed picker sits alongside the voice picker and chooses which [feed](feeds-and-podcasting.md#multiple-feeds) the episode joins. It displays as a "Feed: Auto" row; open it to select a feed. It reads "Feed: Auto (Feed title)" when a feed rule would apply to the pasted URL and names the feed the rule selects. Select a feed to override the rule. The picker appears once there is more than one feed or at least one feed rule.
- The queue displays running and waiting jobs with per-stage progress; a queued or processing job can be canceled. A chapter job displays as "filename, chapter N" in the queue and in Articles. Articles lists finished and failed jobs. A failed job can be requeued from here (URL jobs re-fetch, uploads re-run from the stored original), and a finished one can regenerate its chapters without re-synthesizing audio. When the section is open, Clear failed removes failed and cancelled runs from the list, and Clear all removes every finished run. Each asks for a second click to confirm, and episodes are not affected.
- The Books and Articles sections are both collapsed by default and remember whether you opened them.

### Books

Select "Split into chapters" in the File tab to turn an EPUB or PDF into one episode per chapter. The box appears when any chosen file is an EPUB or PDF and is off by default; with it off, the file becomes one episode as before. With it on, each EPUB or PDF creates a book and queues nothing, and the chapter picker opens so you can choose. A file with no table of contents or bookmark outline is queued as one episode, and a note under the file area says "no chapters found, queued as one episode".

The Books section on Home lists each book with its author, season number, and a count of chapters by status (for example "12 done, 2 queued, 1 failed"). Each row has:

- **Choose chapters** opens the picker.
- **Resume** appears when there is something to resume: chapters you queued earlier that are not done and not running, such as failed or cancelled ones. It requeues them.
- **Audiobook** shows the state of the book's `.m4b` export: not built, waiting to build, building, ready, or build failed. Build audiobook starts the first build. Rebuild appears when the file is out of date or the last build failed. Download audiobook appears whenever a good file exists, even after a failed rebuild. Details opens the size, the length in hours and minutes, "N of M chapters", and any skipped chapters with the reason for each. A failed build shows its error without opening Details. While a build is queued or running, there is no build button, and the row checks the state every few seconds.
- **Delete** removes the book and its stored file after a confirmation. It is refused while any chapter is queued or processing. Episodes already made remain in the feed, but they can no longer be reprocessed.

The chapter picker lists every chapter with its number, title, and word count. Select all, Defaults, and None change the ticks. Front and back matter, such as the copyright page, contents, and notes, are unticked by Defaults. A chapter shorter than `MIN_EXTRACTION_CHARS` is marked "short": Defaults leaves it unticked, but you can select it. A PDF chapter with images OCR can read remains ticked. A chapter with no text is marked "no text" and cannot be ticked. A chapter shorter than `MIN_CLEANUP_CHARS` skips LLM cleanup and the summary, and its extracted text is narrated. Done, queued, and processing chapters display their status and cannot be requeued; failed and cancelled ones can. The button reads "Narrate N chapters" and uses the voice chosen under the Submit button. A book retains a single voice. Random sends no voice, so the voice stored on the book is reused (the label under the list reads "Voice: slot N (book's voice)" once the book has one). A specific slot replaces it. A chapter that expired from the feed under `RETENTION_DAYS` displays as removed. Resume skips it; select it in the picker to narrate it.

## Feed

Feed lists your episodes, with inline players, transcripts, and per-episode actions.

<p align="center">
  <img src="screenshots/feed-desktop.png" alt="Feed, desktop" width="600">
  <img src="screenshots/feed-mobile.png" alt="Feed, mobile" width="190">
</p>

- **Search** covers the whole feed, not the page on screen: it matches episode titles, source URLs, and uploaded filenames as you type. A typed `%` or `_` is literal text, not a wildcard. Clear search or press Escape to reset the query and keep focus in the search field.
- **Pagination** displays 25 episodes per page. The pager appears only when there is more than one page. Deleting the last episode on the last page moves you to the previous page instead of displaying an empty list.
- Per episode: play inline, open the transcript, chapters, or cleaned text, reprocess the entire episode, regenerate chapters individually, or delete it (which also removes its files on disk). A failed action displays the server's reason; for example, regenerating chapters on an episode shorter than `CHAPTERS_MIN_DURATION_SECS` displays the episode length and the minimum.
- The player can skip backward or forward by 15 seconds. Playback speed cycles through 0.75x, 1x, 1.25x, 1.5x, and 2x. This browser remembers each episode's position and speed; finished playback resets the position. Reprocessed audio starts with a fresh position.
- An episode with chapters adds a chapter bar to its player. Previous chapter and Next chapter buttons surround a trigger that displays the position and current title, for example, "2/5" followed by the title. Selecting the trigger opens the chapter list, and selecting an entry seeks to that chapter. Previous chapter, Next chapter, and the chapter list entries are disabled until the audio can seek. Tick marks on the progress rail display where chapters start. Previous chapter restarts the current chapter when playback is more than 3 seconds into it, and otherwise goes to the previous chapter. The chapter file loads on first play or when the list is first opened. If it fails, the player displays "Could not load chapters." with a Retry chapters button. Only episodes of at least `CHAPTERS_MIN_DURATION_SECS` (default 180 seconds) have chapters; see [Chapters](feeds-and-podcasting.md#chapters).
- The page opens on all feeds together, latest first, and each episode is tagged with its feed.
- A feed list above the episodes has one row per feed, with a 44 px artwork thumbnail to the left of its title and episode count, a Copy URL control and a QR button. With a single feed, the title is plain text and there is no filter. When a feed has a remote address through [Culvert](culvert.md), Copy URL is a menu with Copy local feed and Copy remote feed. The QR button opens an Add to your phone popup. For a feed with no remote address, the popup displays the QR code of the local feed URL, with a note about the feed key when the URL includes one. The copied URL includes the feed's key when [authenticated feeds](feeds-and-podcasting.md#authenticated-feeds) are enabled, and you do not need to filter first.
- Select a feed row to display only that feed's episodes; select it a second time to clear the filter. An episode's feed tag does the same. Search works inside the active filter.
- With more than one feed, an episode's actions menu has "Move to feed...", which sends the episode, or its entire book, to another feed. The episode keeps its GUID, so subscribers do not re-download it.

## Setup

The setup page (`/setup`) walks a fresh install through the admin password, AI provider, voice, feed, and feed access. When Audicle generated the encryption key and you have not confirmed saving it, a Save your encryption key step follows. The last screen explains that most podcast apps reject a feed with no episodes, so you create a first episode and then add the feed from the Feed page. Open Audicle ends setup.

- When the server requires a setup token, enter it on the password step or under Settings > System > Admin access. Use the token from the app log unless you set `AUDICLE_SETUP_TOKEN`.
- Continue without a password retains open mode and unlocks the other steps. It is hidden when a setup token is required.
- The feed access step offers the Culvert relay (marked Beta), your own address, or local network only. Selecting the Culvert relay displays the same notice as Settings, with the privacy and acceptable-use links. Nothing changes until you select Turn on Culvert and continue, which enables Culvert and enables feed keys for every feed. The server does both in one save request.
- The Culvert choice is grayed out, with the `AUDICLE_MASTER_PASSPHRASE` hint, when no encryption key is loaded.
- Choosing your own address or local network only disables Culvert without confirmation. Feed keys remain enabled until you disable them in Settings. To limit access to your network, configure your firewall or reverse proxy. When the default feed has a remote address, Copy URL on the Feed page is a menu with Copy local feed and Copy remote feed.
- The Save your encryption key step displays the generated key in a read-only box with a Copy key button. Continue remains disabled until you select I saved this key. The step never appears when `AUDICLE_MASTER_PASSPHRASE` is set, and it is skipped once you have confirmed the key. The key remains in the page only while the step is open. The key is not put in the address, local storage, or the page title.
- The key step always has Skip for now. It does not confirm the key, so Settings displays a reminder until you do. The step has a link, What losing the key means, to the section on losing the key.
- A saved provider can leave the AI provider step unfinished. The step indicates what is missing: "Choose a model to finish this step.", "Add the API key to finish this step.", or "Add the base URL to finish this step." Providers that display a Base URL field require the URL; the others require the key.
- If the key cannot be loaded, the step displays the error with Try again. When no admin password exists, the step does not ask for the key. It indicates that the password must be set first and offers Go to Admin password and Skip for now. It displays no checkbox, Continue, Try again, or reminder note, because Settings displays a reminder only once a password exists.
- The password step asks for the password twice, in Password and Confirm password. Set password remains disabled until both fields match and the password has at least 8 characters. If they differ, the step displays "Passwords do not match." under Confirm password. Settings > System > Admin access asks for New password and Confirm password in the same way, and its button reads Change password.
- The Voice step is done when a voice clip is loaded and has a name, or when the speech backend is remote (`openai-api`) and supplies its own voices. With a clip and no name, the step displays "Give the voice a name to continue." and retains Do this later in Settings. A name saves when the field loses focus or when you press Enter, and the step is then done. Audition is optional and does not affect the step. It plays a sample of the cloned voice, spoken from the text under Audition sample text.
- The Feed step has Title, Author, and an Artwork URL field. It also has the Upload image control from Settings > Publishing > Feeds, with a preview of the image in use. Remove uploaded image appears once an image is uploaded. An upload applies to the default feed immediately and does not wait for Save feed.
- The step list is a grid of two or three columns, with a "Step N of M" counter above it. Enter submits the password, AI provider, and feed steps, including from the setup token field.
- On the AI provider, Voice, Feed, and Feed access steps, an unfinished step has a Do this later in Settings button. A finished step has Continue instead, and is marked done. Any step can be revisited.
- Progress is read from the server, so a reload resumes at the first open step.
- Only a fresh install is sent here. Otherwise, Settings displays a Finish setup link until setup is complete. Skip setup alongside it marks setup complete.
- Once setup is complete, `/setup` redirects to Home.

## Settings

Choose Content, Voice, Publishing, Services, or System from the side navigation. On mobile, use the category selector.

<p align="center">
  <img src="screenshots/settings-desktop.png" alt="Settings, desktop" width="600">
  <img src="screenshots/settings-mobile.png" alt="Settings, mobile" width="190">
</p>

- **System status.** The section at the top of every category displays the version and uptime. It also displays a System health panel with rows for the LLM provider, the speech engine (Speech (TTS)), and Culvert. The Culvert row is hidden when Culvert is disabled. A pill summarizes the rows as Healthy, Warning, Critical, or Checking. Before the first speech probe completes, the speech row is neutral with the detail "checking", and the pill reads Checking unless another row is a warning or critical. Check now on the speech row probes the speech engine immediately. The page refreshes the status every 30 seconds, and the search field does not hide the section. See [How to read System health](DEPLOYMENT.md#system-status). Below System health, an update panel reads "Running {version} ({channel})", followed by "{version} is available on the {channel} channel.", "Update checks are off.", or "Up to date on the selected channel." Its Update settings control opens Channel (Stable or Edge, default Stable), the "Check for updates daily" switch (default on), a Check for updates button, and a Changelog link. With the switch off, nothing is requested until Check for updates is pressed.
- **Search all settings.** Match readable labels, technical keys, or section descriptions across categories. Results open automatically; clearing search or pressing Escape returns to the selected category. Matching phrases are highlighted in browsers that support custom text highlights.

<p align="center">
  <img src="screenshots/settings-search-desktop.png" alt="Settings search across categories" width="600">
</p>

- The save bar counts pending generic settings across categories. It remains visible while saving or displaying a result. Sections with separate save buttons retain their own drafts; voice uploads, voice renames, chime controls, and feed authentication save immediately.
- Each generic settings card has a reset control at its foot, clickable only when something in that card has a saved override or a pending change. Reset restores the environment or code default. It edits the form rather than saving, so a reset is undoable until you press save.
- Drafts survive category changes, search, and collapsing a section while Settings remains open. Reloading or leaving the page still discards unsaved changes.

### Feeds and feed rules

Settings > Publishing > Feeds lists every feed. Add a feed with only a title, then open it to set its description, author, email, language, category, artwork, explicit flag, and retention days. The Artwork area displays the image the feed uses and where it comes from. "Upload image" stores a JPEG or PNG for the feed and "Remove uploaded image" deletes it. The Artwork URL field sits below, and an uploaded image takes precedence over it. An open feed also has an Access key section with a "Require a key" switch, the keyed feed URL, the key, and a Regenerate key button. A field a feed inherits displays the default feed's value as placeholder text and the note "Following the default feed". A "Use default" link on an overridden field returns it to inherit. The default feed is the first entry and cannot be deleted. Deleting another feed removes its episodes and asks you to type the feed title first. When a feed requires a key and the install has no admin password, the list displays a warning. Its Set a password link opens System > Admin access. Anyone who can open Settings can read the keys.

<p align="center">
  <img src="screenshots/settings-feeds-desktop.png" alt="Settings, Publishing, an open feed" width="600">
</p>

The Retention group under Publishing contains only the cleanup hour and migration backup retention, and points to Feeds for per-feed retention.

Settings > Publishing > Feed rules maps source hosts to feeds. A rule applies to new submissions only and never moves an episode already published. See [Multiple feeds](feeds-and-podcasting.md#multiple-feeds).

Category URLs, such as `/settings?category=voice`, support bookmarks and browser Back. Unknown categories open Content. Provider-specific fields appear only for the selected backend.

A warning box at the top of the Settings page, above the sections, appears only when secret encryption needs attention. It reports a missing key, the number of stored secrets still saved as plain text, and the number the current key cannot read. The set-up hint appears only when no key is loaded. When a key is loaded but cannot read some secrets, the box advises restoring the previous passphrase or key file, or re-entering the secrets. It also links to the section on losing the key.

Until you confirm saving a generated key, the same box also displays "You have not confirmed that you saved the encryption key." with an Open Admin access link. The link opens the section every time you select it, even after you collapse it, scrolls the section header into view, and moves focus to it. A link to a section in another category switches to that category first. The line disappears once you confirm the key.

The counts and the key reminder come from `GET /settings`. Settings > Services > Culvert displays a notice when there is no key and keeps the Use Culvert switch off until one is set. Turning Culvert off remains possible. A refused save displays the server's message alongside the control you saved. A site rule whose saved cookies the loaded key cannot read indicates so under its cookie jar field. Entering new cookies replaces them, and saving the field empty deletes them. A stored rule that fails validation is marked invalid with the reason, extraction skips it, and a save is refused until you fix or remove it. Editing the host of a rule that still has saved cookies is refused by the server, and the page displays its message. See [Secret encryption](secret-encryption.md#without-a-key).

Once you set an admin password, you must sign in to use the web interface. Change the password under System > Admin access and the login and session policies under System > Security. Enter the new password twice, in New password and Confirm password. If Audicle generated your encryption key, anyone signed in as admin can view it. See [Secret encryption](secret-encryption.md#viewing-the-generated-key).

Select Show encryption key to move focus to the key. Use Copy key to copy it. Until you confirm, a reminder appears above the key. Select "I saved this key" to confirm. "Key confirmed." replaces the checkbox until you leave the page. Hide encryption key returns focus to Show encryption key. Collapsing the section, switching categories, or hiding the tab also clears the displayed key.

What each group contains is covered in [Configuration](configuration.md).

[< Docs index](README.md)
