import React, { useState, useEffect, useCallback } from 'react';
import {
  Box, Button, Card, CardContent, CircularProgress, Grid, LinearProgress, Link, Stack, Table, TableBody,
  TableCell, TableHead, TableRow, TextField, ToggleButton, ToggleButtonGroup, Typography, Alert,
} from '@mui/material';
import { ArrowBack } from '@mui/icons-material';
import { toast } from 'react-toastify';
import { admin } from '../../services/api';
import { PALETTE } from '../../theme';

const NAMES = {
  google: 'Google', bing: 'Bing', duckduckgo: 'DuckDuckGo', 'other search': 'Other search engines', chatgpt: 'ChatGPT',
  perplexity: 'Perplexity', claude: 'Claude', gemini: 'Gemini', copilot: 'Copilot', youtube: 'YouTube', x: 'X',
  reddit: 'Reddit', facebook: 'Facebook', instagram: 'Instagram', linkedin: 'LinkedIn', tiktok: 'TikTok',
  telegram: 'Telegram', discord: 'Discord', newsletter: 'Newsletter', direct: 'Typed in or unknown',
  'other site': 'Other websites', 'our site': 'Our own pages',
};
const card = { bgcolor: PALETTE.bg1, border: `1px solid ${PALETTE.border1}` };
const num = { fontVariantNumeric: 'tabular-nums' };

/** Where blog readers come from, and the draft that is written every week. */
export default function BlogInsights({ onBack, onOpen, onAdminError }) {
  const [days, setDays] = useState(28);
  const [data, setData] = useState(null);
  const [failed, setFailed] = useState(false);
  const [topic, setTopic] = useState('');
  const [starting, setStarting] = useState(false);

  const load = useCallback((signal) => admin.getBlogInsights(days)
    .then((r) => { if (!signal?.aborted) { setData(r.data); setFailed(false); } })
    .catch((e) => { if (!signal?.aborted) { setFailed(true); onAdminError?.(e, 'Failed to load blog traffic'); } }),
  [days, onAdminError]);

  useEffect(() => {
    const c = new AbortController();
    load(c.signal);
    return () => c.abort();
  }, [load]);

  // A draft takes a few minutes: look again while one is being written.
  const running = !!data?.autodraft?.running;
  useEffect(() => {
    if (!running) return undefined;
    const t = setInterval(() => { if (!document.hidden) load(); }, 15000);
    return () => clearInterval(t);
  }, [running, load]);

  const write = async () => {
    setStarting(true);
    try {
      await admin.writeBlogDraft(topic.trim());
      setTopic('');
      toast.success('Writing. This takes a few minutes, you can leave this page.');
      setData((d) => ({ ...d, autodraft: { ...d.autodraft, running: true } }));
    } catch (e) {
      toast.error(e?.response?.data?.error || 'Could not start a draft.');
    } finally { setStarting(false); }
  };

  const a = data?.autodraft;
  const max = Math.max(1, ...(data?.sources || []).map((s) => s.visits));

  return (
    <Box sx={{ p: { xs: 2, md: 3 } }}>
      <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', mb: 2, flexWrap: 'wrap', gap: 1 }}>
        <Button startIcon={<ArrowBack />} onClick={onBack}>Back to posts</Button>
        <ToggleButtonGroup size="small" exclusive value={days} onChange={(_, v) => v && setDays(v)} aria-label="Time range">
          {[[7, '7 days'], [28, '28 days'], [90, '90 days']].map(([v, l]) => <ToggleButton key={v} value={v} sx={{ px: 1.5 }}>{l}</ToggleButton>)}
        </ToggleButtonGroup>
      </Box>

      {!data ? (failed
        ? <Alert severity="error" action={<Button color="inherit" size="small" onClick={() => load()}>Retry</Button>}>Blog traffic could not be loaded</Alert>
        : <Box sx={{ display: 'grid', placeItems: 'center', py: 6 }}><CircularProgress /></Box>
      ) : (
        <Stack spacing={2}>
          <Card sx={card}><CardContent>
            <Typography variant="subtitle2" fontWeight={600}>Weekly draft</Typography>
            <Typography variant="body2" color="text.secondary" mb={1.5}>
              {!a.ready ? 'Add an OpenRouter or OpenAI key under Secrets & Keys to use this.'
                : a.enabled ? 'Every Monday a topic is researched and one article is saved as a draft. Nothing is published without you.'
                  : 'The weekly draft is switched off (BLOG_AUTODRAFT_ENABLED=0). You can still ask for one here.'}
            </Typography>
            {a.running && <Box mb={1.5}><LinearProgress /><Typography variant="caption" color="text.secondary">Researching and writing</Typography></Box>}
            {!a.running && a.result === 'ok' && (
              <Typography variant="body2" mb={1.5}>Last draft: <Link component="button" type="button" onClick={() => onOpen(a.post_id)}>{a.title}</Link>, {new Date(a.at).toLocaleDateString()}</Typography>
            )}
            {!a.running && a.result === 'failed' && <Alert severity="warning" sx={{ mb: 1.5 }}>Last try failed: {a.error}</Alert>}
            <Stack direction={{ xs: 'column', sm: 'row' }} spacing={1}>
              <TextField size="small" fullWidth label="Topic (leave empty to let it choose)" value={topic}
                onChange={(e) => setTopic(e.target.value)} inputProps={{ maxLength: 200 }} />
              <Button variant="contained" onClick={write} disabled={!a.ready || a.running || starting} sx={{ whiteSpace: 'nowrap' }}>Write a draft now</Button>
            </Stack>
          </CardContent></Card>

          <Grid container spacing={2} sx={{ '&&': { ml: -2 } }}>
            <Grid item xs={12} md={5}>
              <Card sx={{ ...card, height: '100%' }}><CardContent>
                <Typography variant="subtitle2" fontWeight={600}>Where readers come from</Typography>
                <Typography variant="body2" color="text.secondary" mb={1.5}>
                  {data.visits.toLocaleString()} visits, {data.clicks.toLocaleString()} clicks on “Start free”
                </Typography>
                {data.sources.length === 0 && <Typography variant="body2" color="text.secondary">No visits yet. They are counted once articles are published.</Typography>}
                <Stack spacing={1}>
                  {data.sources.map((s) => (
                    <Box key={s.source}>
                      <Stack direction="row" justifyContent="space-between">
                        <Typography variant="body2">{NAMES[s.source] || s.source}</Typography>
                        <Typography variant="body2" sx={num}>{s.visits.toLocaleString()}</Typography>
                      </Stack>
                      <Box sx={{ height: 4, borderRadius: 1, bgcolor: PALETTE.bg3 }}>
                        <Box sx={{ height: 4, borderRadius: 1, bgcolor: PALETTE.blue, width: `${(s.visits / max) * 100}%` }} />
                      </Box>
                    </Box>
                  ))}
                </Stack>
              </CardContent></Card>
            </Grid>
            <Grid item xs={12} md={7}>
              <Card sx={{ ...card, height: '100%', overflowX: 'auto' }}><CardContent>
                <Typography variant="subtitle2" fontWeight={600} mb={1}>Articles by visits</Typography>
                <Table size="small">
                  <TableHead><TableRow>
                    <TableCell>Article</TableCell><TableCell>Main source</TableCell>
                    <TableCell align="right">Visits</TableCell><TableCell align="right">Clicks</TableCell>
                  </TableRow></TableHead>
                  <TableBody>
                    {data.posts.length === 0 && <TableRow><TableCell colSpan={4}><Typography variant="body2" color="text.secondary">Nothing to show yet</Typography></TableCell></TableRow>}
                    {data.posts.map((p) => (
                      <TableRow key={p.slug}>
                        <TableCell sx={{ maxWidth: 280 }}><Link href={`/blog/${p.slug}`} target="_blank" rel="noopener" variant="body2" noWrap display="block">{p.title}</Link></TableCell>
                        <TableCell>{NAMES[p.top_source] || p.top_source}</TableCell>
                        <TableCell align="right" sx={num}>{p.visits.toLocaleString()}</TableCell>
                        <TableCell align="right" sx={num}>{p.clicks.toLocaleString()}</TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </CardContent></Card>
            </Grid>
          </Grid>
        </Stack>
      )}
    </Box>
  );
}
