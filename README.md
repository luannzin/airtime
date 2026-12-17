# airtime

airtime lets Claude run your YouTube channel. It's an MCP server that runs on your machine: add it
to Claude Code and Claude can upload a video with its title, description and tags, schedule it, set
its thumbnail, change any video that's already up, and edit the channel's description, keywords and
banner.

It talks to the YouTube Data API v3 through a Google Cloud project and an OAuth client that are
yours, and the sign-in stays in `~/.airtime` on your machine. Nothing goes through a server of mine.

[What Claude can do](#what-claude-can-do) · [What only YouTube Studio does](#what-only-youtube-studio-does) ·
[Set it up](#set-it-up) · [Quota](#quota) · [How it works](#how-it-works)

## What Claude can do

| Tool | What it does | Quota |
|---|---|---|
| `get_channel` | Reads the channel: name, handle, description, keywords, subscribers and views | 1 unit |
| `list_my_videos` | Lists your uploads, newest first, private and scheduled ones too | 3 units a page |
| `upload_video` | Uploads a video file with its title, description, tags, category, language and privacy, and can schedule it | 1 of 100 uploads a day |
| `update_video` | Changes a video's title, description, tags, category, language, privacy or schedule | 51 units |
| `set_thumbnail` | Sets a video's thumbnail from a JPEG or PNG | 50 units |
| `update_channel_branding` | Changes the channel's description, keywords, country, language or trailer | 51 units |
| `set_banner` | Uploads the channel banner and applies it | 50 units |

`upload_video` won't guess three things, so Claude has to ask you: the privacy (`private`,
`unlisted` or `public`), whether the video is made for kids, and whether it has realistic altered or
synthetic content. The API publishes a video as public when no privacy is given, so airtime
requires one.

A vertical video of 3 minutes or less becomes a Short on its own. The API has no Shorts switch.

To schedule, Claude passes `publish_at` with a time like `2026-12-20T18:00:00-03:00`, and the video
stays private until then. Making a scheduled video public or unlisted cancels the schedule.

A thumbnail can only go on once the video has finished processing (`list_my_videos` shows
`upload_status: processed`), and custom thumbnails need a phone-verified channel
([youtube.com/verify](https://www.youtube.com/verify)).

## What only YouTube Studio does

The API ignores the channel name, and has no way to write the handle, the profile picture or the
links. These stay in [YouTube Studio](https://studio.youtube.com), under **Customization**,
**Profile**:

| Change | Where | Limit |
|---|---|---|
| Channel name | **Name** | Twice in 14 days |
| Handle | **Handle** | Twice in 14 days |
| Profile picture | **Picture**, then **Change** | JPG, GIF, BMP or PNG up to 15 MB |
| Links | **Links**, then **Add link** | Up to 14 |

Each one ends with **Publish**.

## Set it up

You need [uv](https://docs.astral.sh/uv/) and the Google account that owns the channel. Google only
lets an app act on a channel through an OAuth client, and an OAuth client lives in a Google Cloud
project, so the first three parts make yours. They're done once. After that it's one sign-in.

### 1. A Google Cloud project with the YouTube API

1. Open [console.cloud.google.com](https://console.cloud.google.com), click the project picker at
   the top, then **New project**. Name it `airtime` and click **Create**.
2. With that project selected, go to **APIs & Services**, **Library**, search for
   **YouTube Data API v3** and click **Enable**.

### 2. The consent screen

1. Go to **Google Auth platform**, **Branding**, and click **Get started**.
2. App name `airtime`, your email as the user support email, **Next**.
3. Audience **External**, **Next**.
4. Your email as the contact, **Next**, agree to the Google API Services User Data Policy,
   **Continue**, **Create**.
5. In **Audience**, under **Test users**, click **Add users**, add the Google account that owns the
   channel and **Save**.
6. In **Data Access**, click **Add or remove scopes**, filter by `youtube`, tick
   `https://www.googleapis.com/auth/youtube`, then **Update** and **Save**.

### 3. An OAuth client

1. In **Google Auth platform**, **Clients**, click **Create client**.
2. Application type **Desktop app**, name `airtime`. Leave **Use this client for an AI-powered
   agent** off. **Create**.
3. Click **Download JSON** in the dialog that shows the new client. Google shows the secret only
   once, so download it before closing.
4. Save the file as `.airtime/client_secret.json` in your home folder
   (`C:\Users\<you>\.airtime\client_secret.json` on Windows, `~/.airtime/client_secret.json`
   elsewhere).

Google deletes an OAuth client that goes 6 months without being used.

### 4. Add it to Claude Code and sign in

```bash
git clone https://github.com/luannzin/airtime
cd airtime
claude mcp add --scope user airtime -- uv run --directory "$(pwd)" server.py
```

Ask Claude to list your videos. The first time, the browser opens on Google's sign-in. Pick the
account that owns the channel (and the channel, if it's a Brand Account), click **Continue** on
"Google hasn't verified this app", since the app is yours, and allow access. Claude gets the list,
and the token stays in `~/.airtime/token.json` for every call after.

While the app stays in **Testing**, Google ends the sign-in 7 days after you give it, so the
browser opens again then. To stop that, click **Publish app** in **Audience**.

## Quota

Every Google Cloud project gets 10,000 units a day for most calls, and uploads have their own
bucket: 100 `videos.insert` calls a day. The table above shows what each tool spends. Quotas reset
at midnight Pacific time, and Google raises them through the
[Audit and Quota Extension Form](https://support.google.com/youtube/contact/yt_api_form).

Since 2 November 2026, videos uploaded from a project that hasn't been audited are no longer locked
to private, so an audit isn't needed to publish.

## How it works

It's one file, `server.py`, on the official [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk)
and Google's [API client](https://github.com/googleapis/google-api-python-client). Each tool call
reads the token, refreshes it when it has expired, opens the sign-in when there's none or Google
refused the refresh, and builds its own client.

The API clears any field an update leaves out, so a title change alone would wipe the video's tags
and description. Every edit reads the video or the channel first and sends back all of its
writable fields with your changes on top. `uv run test_server.py` checks that merge offline.

Uploads are resumable and retried 3 times. The token can manage the whole channel (the `youtube`
scope), and it never leaves your machine. To undo it all, delete `~/.airtime` and remove airtime at
[myaccount.google.com/permissions](https://myaccount.google.com/permissions).
