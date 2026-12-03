import { describe, it, expect } from 'vitest';
import { describeAction } from './GuildizerPulse';

describe('describeAction', () => {
  it('reads like a sentence', () => {
    expect(describeAction({ action: 'timeout', username: 'ana', category: 'spam' })).toBe('Timed out ana (spam)');
    expect(describeAction({ action: 'ban', username: 'bo', category: 'moderation' })).toBe('Banned bo');
  });
  it('survives missing fields and unknown actions', () => {
    expect(describeAction({ action: 'deleted' })).toBe('Deleted a message from a member');
    expect(describeAction({ action: 'slow_mode', username: 'x', category: 'raid' })).toBe('slow mode: x (raid)');
  });
});
