# Guildizer: Privileged Intent application (draft)

Draft written 2026-12-08. The "Use case" sections below are written for Discord's
reviewers and can be pasted into the Developer Portal form. Everything above them
is for us.

## When we need it (Discord's rules as of 2026-12-08)

Source: [Getting started with privileged intent review](https://docs.discord.com/developers/gateway/getting-started-with-privileged-intent-review).
Re-read it before applying: Discord changed these rules on June 10, 2026 and may again.

- The old "apply at 100 servers" rule is gone. Review is now triggered when more than
  **10,000 unique users** can see the app across all its servers. A few big servers
  can reach that before many small ones do.
- Below that, intents are just switched on in the Bot page. No application.
- Discord notifies us when we cross it. We then have **90 days** to apply. If we miss
  that window, access is removed (we can still apply later).
- While the application is under review the bot keeps working and keeps joining servers.
- Granted access has to be renewed **every year** (another 90-day window after the notice).
- Not covered by that page: the verified badge / app verification. Check the Developer
  Portal's App Verification section separately; don't assume it follows the same threshold.

## What we request

| Intent | Requested | Why |
|---|---|---|
| Server Members (`GUILD_MEMBERS`) | Yes | Join/leave events and member lists drive welcome, verification, raid protection, invite tracking, XP and role rewards. |
| Message Content (`MESSAGE_CONTENT`) | Yes | AutoMod and scam filtering read the text of messages. |
| Presence (`GUILD_PRESENCES`) | **No** | Not used. Keep it switched off. |

## Before submitting (owner checklist)

- [ ] Privacy policy live at telegizer.com/privacy and it names Guildizer/Discord data
      (what is stored, how long, how to delete). Check it covers the points below.
- [ ] Terms of service link in the Developer Portal.
- [ ] Short screen recording (1–2 min, optional but recommended by Discord):
      1) a scam link posted in a test server gets deleted and logged;
      2) a new member joins and gets the welcome message and verification;
      3) the dashboard where the owner turns these on.
- [ ] Re-check every "Verify" note below against the code before pasting.

---

## Use case: Server Members intent

Guildizer is a moderation and community bot that server owners configure from a web
dashboard. It needs member events and member lists for these features, all of which
the server's admins switch on themselves:

- **Welcome and leave messages, auto-roles:** when a member joins, the bot posts the
  admin's welcome message and gives the roles the admin picked. This needs
  `GUILD_MEMBER_ADD` / `GUILD_MEMBER_REMOVE`.
- **Verification and raid protection:** new members are checked (account age,
  verification button) and a burst of joins triggers a lockdown. This needs join events
  as they happen.
- **Invite tracking:** which invite link a new member used, so admins can see where
  members come from.
- **XP, levels and role rewards:** level roles are given and removed as members level
  up, and role changes made outside the bot are recorded in the role history.
- **Member list in the dashboard:** admins search members, see XP and moderation
  history, and export a leaderboard.

**Data handling:** we store the member's Discord user id, the server they belong to,
XP/level, join and last-seen dates, and moderation history (warnings, timeouts) for
servers that use the bot. Usernames and avatars are read from Discord when shown.
Detailed XP events are pruned after 180 days; totals stay. Server owners can delete a
member's data, and data for a server is removed when the owner deletes it from the
dashboard. *(Verify: retention.py windows, the privacy command, and the server-delete
path before pasting.)* The database and bot tokens are encrypted at rest *(verify
hosting details)*; dashboard access requires Discord login and the Manage Server
permission.

## Use case: Message Content intent

Guildizer reads message text only in servers that use it, for features the server's
admins turn on:

- **AutoMod and scam protection:** deletes scam and phishing links, blocked words,
  foreign server invites, mass mentions and spam floods, then warns, times out or bans
  according to the admin's rules. Discord's built-in AutoMod rules are also synced, but
  they can't cover link reputation checks, duplicate-message floods or per-server
  warning ladders, which need the text.
- **Auto-replies and the AI help desk:** answers common questions using the server's
  own knowledge base when a member asks in a configured channel. When the AI can't
  answer, the question is escalated to the server's staff.
- **Reports:** when a member reports a message, a short excerpt (up to 500 characters)
  is saved so staff can review it.

We cannot replace these with slash commands: scam links and spam are posted by members
who will not run a command, and the filter has to see the message to remove it.

**Data handling:** message text is processed in memory and discarded. It is not
stored, with two exceptions that the server's staff trigger: a reported message keeps
an excerpt of up to 500 characters, and when a staff member answers an escalated
question, that question and answer can be saved to the server's own knowledge base.
*(Verify: no other table stores message text; ticket transcripts are posted to
Discord and not kept by us.)* Message text is sent to an AI provider only for servers
that turned on AI replies, and only for messages in the channels they chose.
*(Verify which provider and its data terms, and say so in the privacy policy.)*

XP counts messages but does not need their text.
