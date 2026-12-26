import React, { useEffect } from 'react';
import {
  Box, Typography, Container, Divider, Link,
} from '@mui/material';
import PageHeader from '../components/PageHeader';
import { useLocation, useNavigate } from 'react-router-dom';
import usePageMeta from '../hooks/usePageMeta';
import { SUPPORT_EMAIL } from '../config/support';

const LAST_UPDATED = 'December 3, 2026';
const PRIVACY_EMAIL = SUPPORT_EMAIL;


function Section({ id, title, children }) {
  return (
    <Box id={id} sx={{ mb: { xs: 2.5, sm: 4 }, scrollMarginTop: 80 }}>
      <Typography variant="h6" fontWeight={600} mb={1.5}>{title}</Typography>
      {children}
    </Box>
  );
}

function P({ children }) {
  return (
    <Typography variant="body2" color="text.secondary" lineHeight={1.9} mb={1.5}>
      {children}
    </Typography>
  );
}

function UL({ items }) {
  return (
    <Box component="ul" sx={{ pl: { xs: 2, sm: 3 }, mb: 1.5 }}>
      {items.map((item) => (
        <Typography key={item} component="li" variant="body2" color="text.secondary" mb={0.5} lineHeight={1.8}>
          {item}
        </Typography>
      ))}
    </Box>
  );
}

function PageFooter() {
  const navigate = useNavigate();
  return (
    <>
      <Divider sx={{ mt: 6, mb: 3 }} />
      <Box sx={{ display: 'flex', gap: { xs: 1.5, md: 3 }, flexWrap: 'wrap', pb: 6 }}>
        {[
          { label: 'Terms of Service', path: '/terms' },
          { label: 'Contact', path: '/contact' },
          { label: 'About', path: '/about' },
          { label: 'Back to Home', path: '/' },
        ].map(({ label, path }) => (
          <Typography
            key={path}
            variant="body2"
            color={path === '/privacy' ? 'text.disabled' : 'primary.main'}
            sx={{ cursor: 'pointer' }}
            onClick={() => navigate(path)}
          >
            {label}
          </Typography>
        ))}
      </Box>
    </>
  );
}

// Links like /privacy#guildizer (from the bot's /privacy command and the Discord
// app profile) land on that section, not the top of the page.
function useScrollToHash() {
  const { hash } = useLocation();
  useEffect(() => {
    if (!hash) return;
    const el = document.getElementById(hash.slice(1));
    if (el) el.scrollIntoView();
  }, [hash]);
}

export default function Privacy() {
  useScrollToHash();
  usePageMeta(
    'Privacy Policy',
    'How Telegizer collects, uses, and protects your data. GDPR & CCPA rights, encrypted bot tokens, no data selling.'
  );
  return (
    <Box sx={{ minHeight: '100vh', bgcolor: 'background.default' }}>
      <PageHeader />
      <Container maxWidth="md" sx={{ py: 6 }}>
        <Typography variant="h4" fontWeight={600} mb={1}>Privacy policy</Typography>
        <Typography variant="body2" color="text.disabled" mb={4}>Last updated: {LAST_UPDATED}</Typography>
        <Divider sx={{ mb: 4 }} />

        <P>
          Telegizer ("we", "us", "our") is committed to protecting your privacy. This Privacy Policy
          explains what information we collect, how we use it, and your rights regarding that data.
          By using Telegizer, you agree to the practices described here.
        </P>

        <Section title="1. Information We Collect">
          <Typography variant="subtitle2" fontWeight={600} mb={1}>Account information</Typography>
          <P>
            When you register, we collect your full name, email address, and a hashed version of
            your password. We never store your password in plain text.
          </P>
          <Typography variant="subtitle2" fontWeight={600} mb={1}>Bot & group data</Typography>
          <P>
            To provide the Service, we store your Telegram bot tokens (encrypted at rest), the
            Telegram group IDs your bots manage, and configuration settings you apply (AutoMod
            rules, scheduled messages, custom commands, etc.).
          </P>
          <Typography variant="subtitle2" fontWeight={600} mb={1}>Community member data</Typography>
          <P>
            Telegizer processes Telegram user IDs, usernames, and activity data (XP, warnings,
            message counts) for members in the groups your bot manages. This data is used solely
            to deliver the features you configure — moderation, levels, analytics.
          </P>
          <Typography variant="subtitle2" fontWeight={600} mb={1}>Payment data</Typography>
          <P>
            Payments are processed by NOWPayments (crypto). We do not store your payment
            instrument details. We retain transaction records (order IDs, plan tier, timestamp)
            for billing and accounting purposes.
          </P>
          <Typography variant="subtitle2" fontWeight={600} mb={1}>Usage & log data</Typography>
          <P>
            We collect standard server logs including IP addresses, request timestamps, and
            response codes to operate and improve the service. We do not sell this data.
          </P>
        </Section>

        <Section title="2. How We Use Your Information">
          <UL items={[
            'Provide, operate, and improve the Telegizer platform',
            'Authenticate your account and keep it secure',
            'Process payments and manage subscriptions',
            'Send transactional emails (welcome, password reset, subscription confirmation)',
            'Enforce our Terms of Service and prevent abuse',
            'Analyze aggregate usage patterns to improve the product',
          ]} />
          <P>
            We do not use your data for advertising. We do not sell or share your personal data
            with third parties for marketing purposes.
          </P>
        </Section>

        <Section title="3. Data Storage & Security">
          <P>
            Data is stored in encrypted PostgreSQL databases hosted on Railway. Bot tokens are
            encrypted at the application layer (AES-256) before storage. Passwords are hashed
            using bcrypt and never stored in plain text.
          </P>
          <P>
            All communication between your browser and our servers is encrypted via HTTPS (TLS 1.2+).
            We follow industry-standard security practices, but no system is 100% secure. You are
            responsible for keeping your login credentials confidential.
          </P>
        </Section>

        <Section title="4. AI Features & Message Storage">
          <P>
            When you enable AI Daily Digest or Auto-Reply features, Telegizer temporarily stores
            message content from your linked Telegram groups to generate AI summaries and responses.
          </P>
          <UL items={[
            'Stored for a maximum of 72 hours, then automatically deleted',
            'Encrypted at rest using AES-256',
            'Never shared with third parties or used for training AI models',
            'Stored on US/EU Railway infrastructure',
            'You control this via the "Store Messages for AI Features" toggle per group',
          ]} />
          <P>
            Legal basis (GDPR): Legitimate interests in providing the contracted AI service,
            balanced against member privacy. You must obtain appropriate consent from your group
            members before enabling AI message storage.
          </P>
          <P>
            In groups that allow /report, the bot keeps each active member&apos;s last few messages in
            memory. They are saved only when someone reports that member, so an admin can judge the
            report, and the saved text is deleted after 30 days. When raid mode switches on, the
            activity log keeps a short sample of the message and the accounts involved.
          </P>
        </Section>

        <Section title="5. Third-Party Services">
          <P>Telegizer integrates with the following third-party services:</P>
          <UL items={[
            'Telegram — to run your bots (subject to Telegram\'s Privacy Policy)',
            'NOWPayments — for cryptocurrency payment processing',
            'Railway — for cloud hosting and database infrastructure',
            'Resend / SMTP — for transactional email delivery',
            'OpenRouter — for AI features (platform-provided key only; messages are not retained)',
            'Sentry — for error monitoring (anonymized crash reports only)',
            'PostHog — for product analytics (anonymized usage data)',
            'Plausible — for privacy-first website analytics (no cookies, no personal data)',
          ]} />
          <P>
            Each third party has its own privacy policy. We share only the minimum data necessary
            to deliver the service.
          </P>
        </Section>

        <Section title="6. Cookies & Local Storage">
          <P>
            Telegizer uses secure HTTP-only cookies to store your authentication tokens. Your
            browser's local storage also holds a copy of your session token and basic profile
            data (name, email, plan) so the dashboard and the Telegram Mini App — where
            cross-site cookies may be blocked — can keep you signed in. We do not use
            third-party advertising cookies or tracking pixels. Plausible analytics use no
            cookies; PostHog product analytics run only after you accept the cookie banner.
          </P>
        </Section>

        <Section title="7. Data Retention">
          <P>
            We retain your account and bot configuration data for as long as your account is active.
            If you delete your account, we permanently delete your personal data within 30 days,
            except where required by law (e.g., transaction records for accounting — retained for
            7 years in many jurisdictions).
          </P>
          <P>
            Community member data (Telegram user IDs, XP, warnings) is deleted when you delete
            the associated group configuration.
          </P>
        </Section>

        <Section title="8. Your Rights (GDPR & CCPA)">
          <P>Depending on your location, you may have the following rights:</P>
          <UL items={[
            'Access — request a copy of the personal data we hold about you',
            'Correction — ask us to correct inaccurate data',
            'Deletion — request deletion of your personal data ("right to be forgotten")',
            'Portability — receive your data in a machine-readable format',
            'Objection — object to certain processing of your data',
            'Restriction — ask us to restrict processing in certain circumstances',
          ]} />
          <P>
            To exercise any of these rights, email us at{' '}
            <Link href={`mailto:${PRIVACY_EMAIL}`} color="primary.main" underline="hover">{PRIVACY_EMAIL}</Link>.
            We will respond within 30 days (EU users: within 1 month as required by GDPR).
          </P>
        </Section>

        <Section title="9. Children's Privacy">
          <P>
            Telegizer is not intended for users under 16. We do not knowingly collect personal
            data from children. If you believe we have collected data from a minor, please contact
            us immediately at {PRIVACY_EMAIL} and we will delete it promptly.
          </P>
        </Section>

        <Section title="10. International Transfers">
          <P>
            Your data may be processed in the United States where our infrastructure is hosted.
            If you are based in the EU/EEA, your data is transferred under appropriate safeguards
            (Railway's EU region availability or Standard Contractual Clauses where applicable).
          </P>
        </Section>

        <Section title="11. Changes to This Policy">
          <P>
            We may update this Privacy Policy from time to time. We will notify you of material
            changes via email or an in-app notice at least 14 days before they take effect.
            Continued use of the Service constitutes acceptance of the updated policy. The
            "Last updated" date at the top always reflects the current version.
          </P>
        </Section>

        <Section id="guildizer" title="12. Guildizer (our Discord bot)">
          <P>
            Guildizer is our Discord bot and dashboard. This section covers what it does with the
            data of everyone it meets: server owners, moderators and members of servers that
            added it. Where it differs from the rest of this policy, this section wins.
          </P>
          <Typography variant="subtitle2" fontWeight={600} mb={1}>What Guildizer reads</Typography>
          <P>
            Guildizer uses two data permissions that Discord shows on the bot's profile.
            &quot;Read Messages&quot; (message content) lets it moderate spam and scams, count XP,
            answer questions and run keyword replies. &quot;Members&quot; lets it welcome people,
            protect servers from raids, give level roles and run verification. It reads messages
            as they arrive. It does not keep a copy of your chat history.
          </P>
          <Typography variant="subtitle2" fontWeight={600} mb={1}>What Guildizer stores</Typography>
          <UL items={[
            'Your Discord user ID and username, per server you are active in',
            'XP, level, message and voice-minute counts. Each XP grant is kept for 180 days, then folded into a monthly total',
            'Things you give it: notes, reminders, tasks, wallet addresses, your X (Twitter) handle, campaign submissions and screenshots, role applications',
            'Moderation records: warnings, bans and timeouts, reports, and moderation log entries. These can include a short excerpt of the message involved (up to 500 characters). Log entries are deleted after 180 days',
            'If someone reports you: your last few messages in that server, up to 4, for 30 days. Until then they are only held in memory',
            'Invite tracking: who invited whom to a server',
            'If you sign in to the dashboard with Discord: your Discord ID, username, avatar and the list of servers you are in (the "identify" and "guilds" permissions). We never see your Discord password',
            'How many AI tokens each request used, for cost tracking. Not the text',
          ]} />
          <Typography variant="subtitle2" fontWeight={600} mb={1}>AI providers</Typography>
          <P>
            When a server turns on AI features (AI moderation, knowledge-base answers, image
            questions, /ask or the DM assistant), the relevant message or image is sent to an AI
            provider to get an answer: OpenRouter (which may route to DeepSeek), OpenAI or
            Anthropic. We send only what the request needs, and we don&apos;t use your messages
            to train models. Each provider handles the data under its own policy.
          </P>
          <Typography variant="subtitle2" fontWeight={600} mb={1}>Your controls: the /privacy command</Typography>
          <UL items={[
            'See what Guildizer stores about you, in the server you are in and everywhere else',
            "Turn the AI assistant off for yourself. It then won't read or answer your messages in any server or in DMs. AI moderation still runs, so the switch can't be used to slip spam past a server",
            "Delete your data. This removes, in every server: XP and levels, XP history, wallets, notes, reminders, tasks and your saved X handle, and it unlinks your ID from usage logs. It happens at once and can't be undone",
          ]} />
          <P>
            Some records stay after a deletion because the servers need them for safety and
            payouts: warnings, reports, bans and campaign submissions. Each server&apos;s admins
            control those. To ask for them to be removed, or for a copy of your data, email{' '}
            <Link href={`mailto:${PRIVACY_EMAIL}`} color="primary.main" underline="hover">{PRIVACY_EMAIL}</Link>{' '}
            with your Discord user ID.
          </P>
          <Typography variant="subtitle2" fontWeight={600} mb={1}>When a server removes Guildizer</Typography>
          <P>
            The bot stops reading that server at once. The server&apos;s settings and records stay
            so the owner can add the bot back without losing anything. The owner can ask us to
            delete them.
          </P>
        </Section>

        <Section title="13. Contact">
          <P>
            For privacy-related questions or data requests, contact us at{' '}
            <Link href={`mailto:${PRIVACY_EMAIL}`} color="primary.main" underline="hover">{PRIVACY_EMAIL}</Link>.
            For general support, use{' '}
            <Link href={`mailto:${SUPPORT_EMAIL}`} color="primary.main" underline="hover">{SUPPORT_EMAIL}</Link>.
            We aim to respond within 2 business days.
          </P>
        </Section>

        <PageFooter />
      </Container>
    </Box>
  );
}
