import { minutesFor } from './Giveaways';

test('minutesFor: presets, a date, and dates that are out of range', () => {
  const now = new Date('2026-12-11T10:00').getTime();
  expect(minutesFor({ length: 60 }, now)).toBe(60);
  expect(minutesFor({ length: 'date', until: '2026-12-11T12:00' }, now)).toBe(120);
  for (const until of ['', '2026-12-11T10:02', '2026-12-01T10:00', '2027-06-01T10:00']) {
    expect(minutesFor({ length: 'date', until }, now)).toBeNull();
  }
});
