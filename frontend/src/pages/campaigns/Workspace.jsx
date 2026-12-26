import React, { useState } from 'react';
import { Link as RouterLink, useLocation, useNavigate } from 'react-router-dom';
import {
  Alert, Badge, Box, Button, Chip, Container, Divider, IconButton, ListItemIcon, ListItemText, Menu, MenuItem, Tab, Tabs, Tooltip, Typography,
} from '@mui/material';
import { Add, ArrowBack, ArrowDropDown, Download, Link as LinkIcon, Autorenew, Refresh } from '@mui/icons-material';
import { toast } from 'react-toastify';
import { downloadCsv, exportFilename, fetchAllPages } from '../../utils/csvExport';
import { useWorkspace, usePolled, TYPE_LABEL, STATUS_LABEL } from './common';
import { WorkspaceProvider } from './TelegramProvider';
import Overview from './Overview';
import Directory from './Directory';
import Queue from './Queue';
import Detail from './Detail';
import Create from './Create';
import RaidAutoDialog from '../../components/RaidAutoDialog';
import HelpTip from '../../components/HelpTip';
import { TelegramBotIdentity } from '../../components/tgPhotos';

const X_LABEL = { live: 'Connected and working', rejected: 'Connected, but X rejected the key', disabled: 'Not connected' };

function Shell({ view, children }) {
  const ws = useWorkspace();
  const navigate = useNavigate();
  const location = useLocation();
  const [createAnchor, setCreateAnchor] = useState(null);
  const [toolsAnchor, setToolsAnchor] = useState(null);
  const [keyOpen, setKeyOpen] = useState(false);
  const [raidAutoOpen, setRaidAutoOpen] = useState(false);
  const [xStatus, setXStatus] = useState(null);
  const [exporting, setExporting] = useState(false);
  // Cheap pending counter for the tab badge (refreshes with the rest of the workspace).
  const q = usePolled(() => ws.api.queue({ per_page: 1, status: 'pending' }), [ws.api, ws.tick], { intervalMs: 90000, enabled: ws.ready });
  const pending = q.data?.pending_total;

  // Only look up the X connection when the Tools menu is opened (it is account-level and rarely changes).
  const openTools = (e) => {
    setToolsAnchor(e.currentTarget);
    ws.api.overview({ days: 7 })
      .then((r) => setXStatus(r.data.x_autoverify_status))
      .catch(() => setXStatus('unknown'));
  };

  if (ws.loadError) {
    return (
      <Container maxWidth="sm" sx={{ py: 6 }}>
        <Alert severity="error" action={<Button color="inherit" size="small" component={RouterLink} to={ws.paths?.home || '/groups'}>{ws.paths?.homeLabel || 'My groups'}</Button>}>{ws.loadError}</Alert>
      </Container>
    );
  }

  const exportDirectory = async () => {
    setToolsAnchor(null);
    setExporting(true);
    try {
      const { rows } = await fetchAllPages(async (page) => {
        const r = await ws.api.campaigns({ page, per_page: 100 });
        return { rows: r.data.campaigns, pages: r.data.pages };
      });
      if (!rows.length) { toast.info('No campaigns to export'); return; }
      downloadCsv(exportFilename(ws.groupName || ws.groupId, 'campaigns'),
        ['Campaign ID', 'Title', 'Type', 'Status', 'Starts (UTC)', 'Ends (UTC)', 'Submitted', 'Approved', 'Pending review', 'XP per approval', 'Reward (text)', ws.noun === 'server' ? 'Server post' : 'Group post'],
        rows.map((c) => [c.id, c.title, TYPE_LABEL[c.type] || c.type, STATUS_LABEL[c.status] || c.status, c.starts_at ? `${c.starts_at}Z` : '',
          c.ends_at ? `${c.ends_at}Z` : '', c.submitted, c.approved, c.pending, c.reward_xp, c.reward_label || '', c.post_status]));
      toast.success(`Exported all ${rows.length} campaign${rows.length === 1 ? '' : 's'} in ${ws.groupName || `this ${ws.noun}`}`);
    } catch {
      toast.error('Export failed - nothing was downloaded');
    } finally {
      setExporting(false);
    }
  };

  const tabs = [
    { value: 'overview', label: 'Overview', to: ws.paths.overview },
    { value: 'list', label: 'Campaigns', to: ws.paths.list },
    { value: 'review', label: 'Review queue', to: ws.paths.review },
  ];
  // A campaign goes back to the list it was opened from (with its filters); the other views go back to the group.
  const back = view === 'detail'
    ? { to: location.state?.from || ws.paths.list, label: 'Back to campaigns' }
    : { to: ws.paths.group, label: `Back to ${ws.groupName || ws.noun} dashboard` };
  const tier = String(ws.tier || 'free');
  const planName = ws.planName || `${tier.charAt(0).toUpperCase()}${tier.slice(1)}`;
  const tabValue = tabs.some((t) => t.value === view) ? view : false;

  return (
    <Container maxWidth="xl" sx={{ py: { xs: 1, md: 2 }, px: { xs: 1.5, sm: 3 } }}>
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.75, minWidth: 0 }}>
        <Tooltip title={back.label}>
          <IconButton component={RouterLink} to={back.to} aria-label={back.label} size="small" edge="start">
            <ArrowBack />
          </IconButton>
        </Tooltip>
        <Typography variant="h5" component="h1" fontWeight={600} noWrap sx={{ flex: 1, minWidth: 0, lineHeight: 1.2, fontSize: { xs: '1.125rem', sm: '1.5rem' } }}>Campaigns</Typography>
        <Button variant="outlined" size="small" endIcon={<ArrowDropDown />} onClick={openTools} disabled={exporting} sx={{ flexShrink: 0 }}>
          Tools
        </Button>
        <Button variant="contained" size="small" startIcon={<Add />} onClick={(e) => setCreateAnchor(e.currentTarget)} disabled={ws.isViewer} sx={{ flexShrink: 0, whiteSpace: 'nowrap' }}>
          New campaign
        </Button>
        <Menu anchorEl={createAnchor} open={!!createAnchor} onClose={() => setCreateAnchor(null)}>
          {ws.ui.TYPES.map((t) => (
            <MenuItem key={t.value} onClick={() => { setCreateAnchor(null); navigate(ws.paths.create(t.value)); }}>
              <Box component="span" sx={{ mr: 1 }} aria-hidden>{t.emoji}</Box> {t.label}
            </MenuItem>
          ))}
        </Menu>
        <Menu anchorEl={toolsAnchor} open={!!toolsAnchor} onClose={() => setToolsAnchor(null)}>
          <MenuItem onClick={exportDirectory}>
            <ListItemIcon><Download fontSize="small" /></ListItemIcon>
            <ListItemText primary="Export all campaigns (CSV)" secondary={`Every campaign in this ${ws.noun}`} />
          </MenuItem>
          <Divider />
          {ws.api.raidAuto && !ws.isViewer && (
            <MenuItem onClick={() => { setToolsAnchor(null); setRaidAutoOpen(true); }}>
              <ListItemIcon><Autorenew fontSize="small" /></ListItemIcon>
              <ListItemText primary="Continuous raids" secondary="Start a raid for each new tweet" />
            </MenuItem>
          )}
          <MenuItem onClick={() => { setToolsAnchor(null); setKeyOpen(true); }}>
            <ListItemIcon><LinkIcon fontSize="small" /></ListItemIcon>
            <ListItemText primary="X (Twitter) verification" secondary={xStatus ? (X_LABEL[xStatus] || 'Status unavailable') : 'Checking…'} />
          </MenuItem>
        </Menu>
      </Box>
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.75, minWidth: 0, mt: 0.5 }}>
        <Chip size="small" variant="outlined" label={ws.groupName || `Loading ${ws.noun}…`} sx={{ minWidth: 0 }} />
        {ws.tier && <Chip size="small" variant="outlined" color={ws.isPaid ? 'primary' : 'default'} label={planName} sx={{ flexShrink: 0 }} />}
        <HelpTip title="About these pages">
          <Typography variant="body2" color="text.secondary">{ws.planNote(ws.isPaid, ws.tier)}</Typography>
          <Typography variant="body2" color="text.secondary" sx={{ mt: 1 }}>
            Everything here belongs to this {ws.noun} only, with times in {ws.tz}. Numbers update about once a minute while the page is open.
          </Typography>
        </HelpTip>
        <Tooltip describeChild title="Refresh the numbers">
          <span><IconButton size="small" aria-label="Refresh" onClick={ws.bump} disabled={!ws.ready}><Refresh fontSize="small" /></IconButton></span>
        </Tooltip>
      </Box>

      {ws.isViewer && <Alert severity="info" sx={{ mt: 1 }}>You have view-only access to this {ws.noun}. You can read campaigns and submissions, but not change or review them.</Alert>}

      <Tabs value={tabValue} variant="scrollable" scrollButtons="auto" allowScrollButtonsMobile aria-label="Campaign workspace sections"
        sx={{ borderBottom: 1, borderColor: 'divider', mb: 1.5, minHeight: 40, '& .MuiTab-root': { minHeight: 40, py: 0.5 } }}>
        {tabs.map((t) => (
          <Tab key={t.value} value={t.value} component={RouterLink} to={t.to} sx={{ textTransform: 'none', fontWeight: 600 }}
            label={t.value === 'review' && pending ? (
              <Badge color="warning" badgeContent={pending > 99 ? '99+' : pending} sx={{ '& .MuiBadge-badge': { right: 0, top: 4 } }}>
                <span style={{ paddingRight: 22 }}>{t.label}</span>
              </Badge>
            ) : t.label} />
        ))}
      </Tabs>

      {children}

      {ws.api.raidAuto && (
        <RaidAutoDialog open={raidAutoOpen} onClose={() => setRaidAutoOpen(false)} api={ws.api.raidAuto}
          channels={ws.platform === 'discord' ? ws.channels : null} noun={ws.noun} />
      )}

      <ws.ui.XKeyDialog open={keyOpen} onClose={() => setKeyOpen(false)} onSaved={(s) => { if (s) setXStatus(s); ws.bump(); }} />
    </Container>
  );
}

// Shell + the five views. Shared with Guildizer, which wraps it in its own provider.
export function WorkspaceBody({ view }) {
  return (
    <Shell view={view}>
      {view === 'overview' && <Overview />}
      {view === 'list' && <Directory />}
      {view === 'review' && <Queue />}
      {view === 'detail' && <Detail />}
      {view === 'create' && <Create />}
    </Shell>
  );
}

export default function CampaignWorkspace({ view }) {
  return (
    <WorkspaceProvider>
      <TelegramBotIdentity><WorkspaceBody view={view} /></TelegramBotIdentity>
    </WorkspaceProvider>
  );
}

