import { nextBoundary } from './StoryHero';
import { TELEGIZER_STORY, GUILDIZER_STORY, ECHO_STORY } from './stories';

const scene = {
  dur: 5000,
  events: [
    { t: 0, type: 'msg' },
    { t: 800, type: 'msg' },
    { t: 1200, type: 'stamp', dur: 1500 },
    { t: 3000, type: 'remove', target: 'a' },
  ],
};

describe('nextBoundary', () => {
  it('steps to the next event, stamp end, then chapter end', () => {
    expect(nextBoundary(scene, 0)).toBe(800);
    expect(nextBoundary(scene, 800)).toBe(1200);
    expect(nextBoundary(scene, 1200)).toBe(2700); // stamp ends
    expect(nextBoundary(scene, 2700)).toBe(3000);
    expect(nextBoundary(scene, 3000)).toBe(5000);
  });

  it('resumes from a paused point between events', () => {
    expect(nextBoundary(scene, 950)).toBe(1200);
  });

  it('always moves forward on every real chapter', () => {
    [TELEGIZER_STORY, GUILDIZER_STORY, ECHO_STORY].forEach((story) => story.scenes.forEach((sc) => {
      let t = 0;
      let steps = 0;
      while (t < sc.dur && steps < 500) { const n = nextBoundary(sc, t); expect(n).toBeGreaterThan(t); t = n; steps += 1; }
      expect(t).toBe(sc.dur);
    }));
  });
});
