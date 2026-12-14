import { changeParts } from './RoleHistory';

test('a Discord role change splits into what was added and removed', () => {
  expect(changeParts('Added VIP, OG; Removed Unverified (changed in Discord)')).toEqual(['Added VIP, OG', 'Removed Unverified']);
  expect(changeParts('Level 5 reward')).toEqual(['Level 5 reward']);
  expect(changeParts(null)).toEqual([]);
});
