import React from 'react';
import { createRoot } from 'react-dom/client';
import { act } from 'react-dom/test-utils';
import Quizzes from './Quizzes';
import { questionProblem } from './QuestionDialog';

vi.mock('react-toastify', () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

global.IS_REACT_ACT_ENVIRONMENT = true;

const Card = ({ title, badge, children }) => (
  <section aria-label={title}><h2>{title}</h2>{typeof badge === 'string' ? <span>{badge}</span> : badge}{children}</section>
);
const target = {
  fromConfig: (c) => ({ topic_id: c.topic_id || null }),
  ready: () => true,
  text: () => '',
  fields: () => null,
};

function overview(over = {}) {
  return {
    config: { auto: false, every_hours: 24, open_minutes: 10, xp_first: 20, xp_correct: 5, topic_id: null, ai_fill: false,
      review: true, use_files: true, use_sources: true, use_replies: true, next_at: null, last_error: null },
    questions: [
      { id: 1, question: 'Sky colour?', options: ['Blue', 'Green'], correct: 0, explanation: '', origin: 'manual', source: '', status: 'ready', times_asked: 0 },
      { id: 2, question: 'AI fact?', options: ['Yes', 'No'], correct: 1, explanation: '', origin: 'ai', source: 'File: guide.txt', status: 'pending', times_asked: 0 },
    ],
    rounds: [{ id: 9, question: 'Old one', options: ['a', 'b'], correct: 0, status: 'ended', correct_count: 2, answer_count: 3,
      first: { id: '1', name: '@ann' }, ends_at: '2026-12-10T10:00:00Z', post_at: '2026-12-10T09:50:00Z', automatic: false }],
    leaders: [{ id: '1', name: '@ann', correct: 4 }],
    material: { file: 1, source: 0, reply: 0 },
    ai: { available: true, reason: null, left: 20 },
    limits: { bank: 500, queued: 20, ai_batches: 20, plan: 'pro' },
    kill_switch: false,
    ...over,
  };
}

async function mount(data) {
  const api = { get: vi.fn().mockResolvedValue({ data }), editQuestion: vi.fn().mockResolvedValue({ data: {} }) };
  const el = document.createElement('div');
  document.body.appendChild(el);
  const root = createRoot(el);
  await act(async () => {
    root.render(<Quizzes api={api} place="group" Card={Card} target={target} />);
  });
  await act(async () => { await Promise.resolve(); await Promise.resolve(); });
  return { el, api, root };
}

test('questionProblem matches the server rules', () => {
  expect(questionProblem({ question: '', options: ['a', 'b'] })).toMatch(/Write/);
  expect(questionProblem({ question: 'Q', options: ['a', ''] })).toMatch(/every answer/);
  expect(questionProblem({ question: 'Q', options: ['Yes', 'yes '] })).toMatch(/same/);
  expect(questionProblem({ question: 'Q', options: ['a', 'b'] })).toBe('');
});

test('opens on the review list when AI questions wait, and shows results and leaders', async () => {
  const { el, root } = await mount(overview());
  expect(el.textContent).toContain('AI fact?');
  expect(el.textContent).toContain('File: guide.txt');
  expect(el.textContent).not.toContain('Sky colour?');
  expect(el.textContent).toContain('2 of 3 right · First: @ann');
  expect(el.textContent).toContain('4 correct');
  expect(el.textContent).toContain('1 to review');
  act(() => root.unmount());
});

test('AI button explains why it is off', async () => {
  const { el, root } = await mount(overview({ material: { file: 0, source: 0, reply: 0 }, questions: [] }));
  const ai = [...el.querySelectorAll('button')].find((b) => b.textContent.includes('Write with AI'));
  expect(ai.disabled).toBe(true);
  expect(el.textContent).toContain('No questions yet.');
  act(() => root.unmount());
});

test('approving a question calls the API', async () => {
  const { el, api, root } = await mount(overview());
  const approve = [...el.querySelectorAll('button')].find((b) => b.textContent === 'Approve');
  await act(async () => { approve.click(); });
  expect(api.editQuestion).toHaveBeenCalledWith(2, { status: 'ready' });
  act(() => root.unmount());
});
