import { describe, expect, it } from 'vitest';
import { describeEvent } from './AIActivityPanel';
import { escalationParts, describeEscalation } from './WarningsPanel';

describe('describeEvent', () => {
  it('splits "Action: subject" and tidies a shouting, emoji-led subject', () => {
    expect(describeEvent({ action: 'Scheduled message sent: 🚨 DAILY SECURITY REMINDER' }))
      .toEqual({ title: 'Scheduled message sent', subject: 'Daily security reminder' });
  });
  it('keeps plain actions whole and hides an "untitled" subject', () => {
    expect(describeEvent({ action: 'FAQ answer generated' })).toEqual({ title: 'FAQ answer generated', subject: '' });
    expect(describeEvent({ action: 'Scheduled message sent: untitled' }).subject).toBe('');
  });
  it('drops a leading emoji from the action itself', () => {
    expect(describeEvent({ action: '⚠️ Forwarding paused to -100' }).title).toBe('Forwarding paused to -100');
  });
});

describe('escalationParts', () => {
  it('returns one whole step per entry so steps wrap as units', () => {
    const e = { steps: [{ at_warning: 5, label: 'banned 1d' }, { at_warning: 6, label: 'banned', time_window_hours: 48 }] };
    expect(escalationParts(e)).toEqual(['5 → banned 1d', '6 → banned (within 2d)']);
    expect(describeEscalation(e)).toBe('5 → banned 1d · 6 → banned (within 2d)');
  });
  it('handles no policy', () => {
    expect(escalationParts(null)).toBeNull();
    expect(escalationParts({ steps: [] })).toEqual(['No automatic action']);
  });
});
