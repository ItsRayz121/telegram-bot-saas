import React from 'react';
import {
  Box, Paper, Stack, Table, TableBody, TableCell, TableContainer, TableHead, TableRow, Typography, useTheme,
} from '@mui/material';
import useMediaQuery from '@mui/material/useMediaQuery';

const cell = (col, row) => (col.render ? col.render(row) : row[col.key]);
const keyOf = (row, rowKey, i) => (typeof rowKey === 'function' ? rowKey(row, i) : row[rowKey] ?? i);

/**
 * A table on desktop, a stack of cards on phones. Never scrolls sideways.
 *
 * columns: [{ key, label, render?(row), align?, primary?, hideOnPhone?, phoneWide? }]
 *   primary      shown as the card title (ellipsized); usually the name column
 *   hideOnPhone  dropped from the card (e.g. a long ID already in the title)
 *   phoneWide    takes the full card width instead of half
 * rows, rowKey (field name or fn), empty (text when no rows),
 * onRowClick(row), renderCard(row) to replace the default card, actions(row)
 * for a trailing node (menu, button) in both layouts.
 */
export default function ResponsiveTable({
  columns, rows, rowKey = 'id', empty = 'Nothing yet.', onRowClick, renderCard, actions, size = 'small', sx,
}) {
  const theme = useTheme();
  const phone = useMediaQuery(theme.breakpoints.down('md'));

  if (!rows?.length) {
    return <Typography variant="body2" color="text.secondary" sx={{ py: 1.5, ...sx }}>{empty}</Typography>;
  }

  if (phone) {
    const primary = columns.find((c) => c.primary);
    const rest = columns.filter((c) => !c.primary && !c.hideOnPhone);
    return (
      <Stack spacing={1} sx={{ minWidth: 0, ...sx }}>
        {rows.map((row, i) => (renderCard ? (
          <React.Fragment key={keyOf(row, rowKey, i)}>{renderCard(row, i)}</React.Fragment>
        ) : (
          <Paper
            key={keyOf(row, rowKey, i)}
            variant="outlined"
            onClick={onRowClick ? () => onRowClick(row) : undefined}
            sx={{ p: 1.25, borderRadius: 2, minWidth: 0, cursor: onRowClick ? 'pointer' : 'default' }}
          >
            {(primary || actions) && (
              <Stack direction="row" alignItems="center" spacing={1} sx={{ minWidth: 0, mb: rest.length ? 0.75 : 0 }}>
                {primary && (
                  <Typography
                    variant="body2" fontWeight={600}
                    sx={{ flex: 1, minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}
                  >
                    {cell(primary, row)}
                  </Typography>
                )}
                {actions && <Box sx={{ flexShrink: 0 }} onClick={(e) => e.stopPropagation()}>{actions(row)}</Box>}
              </Stack>
            )}
            {rest.length > 0 && (
              <Box sx={{ display: 'grid', gridTemplateColumns: 'repeat(2, minmax(0, 1fr))', columnGap: 1.5, rowGap: 0.5 }}>
                {rest.map((col) => (
                  <Box key={col.key} sx={{ minWidth: 0, gridColumn: col.phoneWide ? 'span 2' : undefined }}>
                    <Typography component="span" variant="caption" color="text.secondary" sx={{ display: 'block', lineHeight: 1.3 }}>
                      {col.label}
                    </Typography>
                    <Box sx={{ fontSize: '0.85rem', minWidth: 0, overflowWrap: 'anywhere' }}>{cell(col, row) ?? '—'}</Box>
                  </Box>
                ))}
              </Box>
            )}
          </Paper>
        )))}
      </Stack>
    );
  }

  return (
    <TableContainer sx={{ border: 1, borderColor: 'divider', borderRadius: 2, ...sx }}>
      <Table size={size}>
        <TableHead>
          <TableRow>
            {columns.map((c) => <TableCell key={c.key} align={c.align}>{c.label}</TableCell>)}
            {actions && <TableCell />}
          </TableRow>
        </TableHead>
        <TableBody>
          {rows.map((row, i) => (
            <TableRow
              key={keyOf(row, rowKey, i)} hover={Boolean(onRowClick)}
              onClick={onRowClick ? () => onRowClick(row) : undefined}
              sx={{ cursor: onRowClick ? 'pointer' : 'default' }}
            >
              {columns.map((c) => <TableCell key={c.key} align={c.align}>{cell(c, row) ?? '—'}</TableCell>)}
              {actions && <TableCell align="right" onClick={(e) => e.stopPropagation()}>{actions(row)}</TableCell>}
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </TableContainer>
  );
}
