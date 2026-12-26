import React, { useState, useEffect, useCallback } from 'react';
import {
  Box, AppBar, Toolbar, Typography, IconButton, Card, CardContent,
  Grid, CircularProgress, Select, MenuItem, FormControl, InputLabel,
  Table, TableBody, TableCell, TableContainer, TableHead, TableRow,
  useMediaQuery, useTheme, Alert, Button,
} from '@mui/material';
import { ArrowBack, Group, PersonAdd, Shield, TrendingUp } from '@mui/icons-material';
import {
  XAxis, YAxis, CartesianGrid, Tooltip, ResponsiveContainer,
  PieChart, Pie, Cell, BarChart, Bar,
  LabelList,
} from '../utils/rechartsMotion';
import { useNavigate, useParams } from 'react-router-dom';
import { analytics } from '../services/api';
import DailyBars from '../components/charts/DailyBars';
import { TgAvatar } from '../components/tgPhotos';

const PIE_COLORS = ['#4a9ff5', '#4fb3a5', '#62b3cf', '#4cc38a', '#e2a336', '#eb5257'];

function StatCard({ icon, label, value, color = 'primary.main' }) {
  return (
    <Card>
      <CardContent sx={{ display: 'flex', alignItems: 'center', gap: 2 }}>
        <Box sx={{ p: 1.5, borderRadius: 2, bgcolor: `${color}22` }}>
          {React.cloneElement(icon, { sx: { color } })}
        </Box>
        <Box>
          <Typography variant="h5" fontWeight={600}>{value}</Typography>
          <Typography variant="body2" color="text.secondary">{label}</Typography>
        </Box>
      </CardContent>
    </Card>
  );
}

function EmptyChart({ height = 220, message = 'No data yet' }) {
  return (
    <Box
      sx={{
        height,
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        color: 'text.disabled',
        border: '1px dashed',
        borderColor: 'divider',
        borderRadius: 2,
      }}
    >
      <Typography variant="body2">{message}</Typography>
    </Box>
  );
}

export default function GroupAnalytics() {
  const theme = useTheme();
  const isMobile = useMediaQuery(theme.breakpoints.down('sm'));
  const chartH = isMobile ? 170 : 260;
  const chartHSm = isMobile ? 140 : 220;
  const navigate = useNavigate();
  const { id: botId, groupId } = useParams();
  const [data, setData] = useState(null);
  const [days, setDays] = useState(30);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState(null);

  const fetchData = useCallback(async () => {
    setLoading(true);
    setLoadError(null);
    try {
      const res = await analytics.getGroupAnalytics(botId, groupId, { days });
      setData(res.data.analytics);
    } catch (err) {
      setLoadError(err?.response?.data?.error || 'Failed to load analytics');
    } finally {
      setLoading(false);
    }
  }, [botId, groupId, days]);

  useEffect(() => {
    fetchData();
  }, [fetchData]);

  const groupName = data?.group?.group_name || 'Group Analytics';
  const hasGrowth = (data?.member_growth || []).some((d) => d.new_members > 0);
  const hasMod = (data?.mod_actions || []).length > 0;
  const hasLevels = (data?.level_distribution || []).length > 0;
  const hasTopMembers = (data?.top_members || []).length > 0;

  return (
    <Box sx={{ minHeight: '100vh', bgcolor: 'background.default' }}>
      <AppBar position="sticky" elevation={0} sx={{ borderBottom: '1px solid', borderColor: 'divider' }}>
        <Toolbar>
          <IconButton aria-label="Back" edge="start" onClick={() => navigate(`/bot/${botId}`)} sx={{ mr: 1 }}>
            <ArrowBack />
          </IconButton>
          <Box sx={{ flexGrow: 1, minWidth: 0 }}>
            <Typography variant="h6" fontWeight={600} noWrap>
              {groupName}
            </Typography>
            <Typography variant="caption" color="text.secondary">
              Group analytics
            </Typography>
          </Box>
          <FormControl size="small" sx={{ minWidth: { xs: 90, sm: 120 } }}>
            <InputLabel>Range</InputLabel>
            <Select value={days} label="Range" onChange={(e) => setDays(e.target.value)}>
              <MenuItem value={7}>7 days</MenuItem>
              <MenuItem value={30}>30 days</MenuItem>
              <MenuItem value={90}>90 days</MenuItem>
            </Select>
          </FormControl>
        </Toolbar>
      </AppBar>

      {loading ? (
        <Box sx={{ display: 'flex', justifyContent: 'center', mt: 8 }}>
          <CircularProgress />
        </Box>
      ) : loadError ? (
        <Box sx={{ maxWidth: 600, mx: 'auto', p: { xs: 2, md: 3 } }}>
          <Alert
            severity="error"
            action={
              <>
                <Button color="inherit" size="small" onClick={fetchData}>Retry</Button>
                <Button color="inherit" size="small" onClick={() => navigate(`/bot/${botId}`)}>Back</Button>
              </>
            }
          >
            {loadError}
          </Alert>
        </Box>
      ) : (
        <Box sx={{ maxWidth: 1200, mx: 'auto', p: { xs: 2, md: 3 } }}>
          {/* Stat cards */}
          <Grid container spacing={2} mb={3}>
            <Grid item xs={6} md={3}>
              <StatCard
                icon={<Group />}
                label="Total members"
                value={data?.summary?.total_members || 0}
              />
            </Grid>
            <Grid item xs={6} md={3}>
              <StatCard
                icon={<PersonAdd />}
                label={`New (${days}d)`}
                value={data?.summary?.new_members || 0}
                color="#4cc38a"
              />
            </Grid>
            <Grid item xs={6} md={3}>
              <StatCard
                icon={<TrendingUp />}
                label="Tracked members"
                value={data?.summary?.tracked_members || 0}
                color="#4fb3a5"
              />
            </Grid>
            <Grid item xs={6} md={3}>
              <StatCard
                icon={<Shield />}
                label="Mod actions"
                value={data?.summary?.total_mod_actions || 0}
                color="#eb5257"
              />
            </Grid>
          </Grid>

          {/* Member Growth + Level Distribution */}
          <Grid container spacing={2} mb={2}>
            <Grid item xs={12} md={8}>
              <Card>
                <CardContent>
                  <Typography variant="h6" fontWeight={600} mb={2}>Member growth</Typography>
                  {hasGrowth ? (
                    <DailyBars series={data.member_growth} keys={[{ key: 'new_members', label: 'New members', color: '#4a9ff5' }]} />
                  ) : (
                    <EmptyChart height={chartH} message="No member activity tracked yet" />
                  )}
                </CardContent>
              </Card>
            </Grid>
            <Grid item xs={12} md={4}>
              <Card sx={{ height: '100%' }}>
                <CardContent>
                  <Typography variant="h6" fontWeight={600} mb={2}>Level distribution</Typography>
                  {hasLevels ? (
                    <ResponsiveContainer width="100%" height={chartH}>
                      <PieChart>
                        <Pie
                          data={data.level_distribution}
                          dataKey="count"
                          nameKey="level"
                          cx="50%"
                          cy="50%"
                          outerRadius={90}
                          label={({ level }) => `Lvl ${level}`}
                          labelLine={false}
                        >
                          {data.level_distribution.map((_, i) => (
                            <Cell key={i} fill={PIE_COLORS[i % PIE_COLORS.length]} />
                          ))}
                        </Pie>
                        <Tooltip contentStyle={{ background: '#1f2024', border: '1px solid #323338' }} />
                      </PieChart>
                    </ResponsiveContainer>
                  ) : (
                    <EmptyChart height={chartH} message="No XP activity yet" />
                  )}
                </CardContent>
              </Card>
            </Grid>
          </Grid>

          {/* Mod Actions + Top Members */}
          <Grid container spacing={2}>
            <Grid item xs={12} md={7}>
              <Card>
                <CardContent>
                  <Typography variant="h6" fontWeight={600} mb={2}>Moderation actions</Typography>
                  {hasMod ? (
                    <ResponsiveContainer width="100%" height={chartHSm}>
                      <BarChart data={data.mod_actions} margin={{ top: 20 }}>
                        <CartesianGrid strokeDasharray="3 3" stroke="#323338" />
                        <XAxis dataKey="action" tick={{ fontSize: 11, fill: '#a3a5ac' }} />
                        <YAxis tick={{ fontSize: 11, fill: '#a3a5ac' }} />
                        <Tooltip contentStyle={{ background: '#1f2024', border: '1px solid #323338' }} />
                        <Bar dataKey="count" fill="#4fb3a5" radius={[4, 4, 0, 0]}><LabelList dataKey="count" position="top" fill="#ececee" fontSize={11} /></Bar>
                      </BarChart>
                    </ResponsiveContainer>
                  ) : (
                    <EmptyChart height={chartHSm} message="No moderation actions recorded" />
                  )}
                </CardContent>
              </Card>
            </Grid>
            <Grid item xs={12} md={5}>
              <Card sx={{ height: '100%' }}>
                <CardContent>
                  <Typography variant="h6" fontWeight={600} mb={2}>Top members</Typography>
                  {hasTopMembers ? (
                    <TableContainer sx={{ overflowX: 'auto' }}>
                      <Table size="small">
                        <TableHead>
                          <TableRow>
                            <TableCell>#</TableCell>
                            <TableCell>User</TableCell>
                            <TableCell align="right">XP</TableCell>
                            <TableCell align="right">Lvl</TableCell>
                          </TableRow>
                        </TableHead>
                        <TableBody>
                          {data.top_members.map((m, i) => (
                            <TableRow key={i} hover>
                              <TableCell>
                                <Typography variant="body2" color="text.secondary">{i + 1}</Typography>
                              </TableCell>
                              <TableCell>
                                <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
                                  <TgAvatar photo={m.telegram_user_id ? `u:${m.telegram_user_id}` : null} sx={{ width: 24, height: 24, fontSize: 11, bgcolor: PIE_COLORS[i % PIE_COLORS.length] }}>
                                    {(m.username || '?')[0].toUpperCase()}
                                  </TgAvatar>
                                  <Typography variant="body2" noWrap>{m.username}</Typography>
                                </Box>
                              </TableCell>
                              <TableCell align="right">
                                <Typography variant="body2">{(m.xp ?? 0).toLocaleString()}</Typography>
                              </TableCell>
                              <TableCell align="right">
                                <Typography variant="body2">{m.level}</Typography>
                              </TableCell>
                            </TableRow>
                          ))}
                        </TableBody>
                      </Table>
                    </TableContainer>
                  ) : (
                    <EmptyChart height={180} message="No member XP tracked yet" />
                  )}
                </CardContent>
              </Card>
            </Grid>
          </Grid>
        </Box>
      )}
    </Box>
  );
}
