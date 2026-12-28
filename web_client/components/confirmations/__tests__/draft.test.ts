import { parseWindow, reconcileDraft, type WindowText } from '../draft';

describe('reconcileDraft — what the client typed against what the server sends', () => {
  it('keeps what the client touched, even when the server changed it', () => {
    const next = reconcileDraft({ mq: '18', mq_pareti: '' }, new Set(['mq']), { mq: '6', mq_pareti: '' });

    expect(next).toEqual({ mq: '18', mq_pareti: '' });
  });

  it('takes the server value of what the client did not touch, and adds what is new', () => {
    const next = reconcileDraft({ mq: '6' }, new Set<string>(), { mq: '7', mq_pareti: '20' });

    expect(next).toEqual({ mq: '7', mq_pareti: '20' });
  });

  it('drops what the server no longer asks for, touched or not', () => {
    const next = reconcileDraft({ mq: '18', mq_pareti: '20' }, new Set(['mq']), { mq_pareti: '20' });

    expect(next).toEqual({ mq_pareti: '20' });
  });

  it('takes the server value of a touched field that came back after leaving', () => {
    const next = reconcileDraft({}, new Set(['mq']), { mq: '9' });

    expect(next).toEqual({ mq: '9' });
  });
});

describe('parseWindow — what the client typed for a row of windows', () => {
  const TEXT: WindowText = { kind: 'finestra', count: '2', width: '1,20', height: '1.40', opening: null };

  it('reads metres with a comma or a point, and an opening nobody gave', () => {
    expect(parseWindow(TEXT)).toEqual({ row: { kind: 'finestra', count: 2, width_m: 1.2, height_m: 1.4, opening: null } });
  });

  it('reads a row without sizes', () => {
    expect(parseWindow({ ...TEXT, width: ' ', height: '' })).toMatchObject({ row: { width_m: null, height_m: null } });
  });

  it.each([
    ['no number', { count: '' }, 'count'],
    ['zero windows', { count: '0' }, 'count'],
    ['half a window', { count: '1,5' }, 'count'],
    ['too many', { count: '51' }, 'count'],
    ['one side only', { height: '' }, 'sides'],
    ['words', { width: 'un metro' }, 'number'],
    ['centimetres', { width: '120' }, 'centimetres'],
    ['a side too small', { width: '0,1' }, 'range'],
    ['a side too large', { height: '7' }, 'range'],
  ])('says what is wrong with %s', (_label, patch, problem) => {
    expect(parseWindow({ ...TEXT, ...patch })).toEqual({ problem });
  });
});
