import { beforeEach, describe, expect, it } from 'vitest';
import { loadSettings, resolveToken, saveSettings } from './settings';

describe('settings token saving', () => {
  beforeEach(() => {
    localStorage.clear();
  });

  it('keeps the existing token when the input is empty', () => {
    saveSettings({ baseUrl: 'https://tvhub.example', token: 'saved-token' });
    const saved = saveSettings({
      baseUrl: 'https://tvhub.example',
      token: resolveToken('', loadSettings().token),
    });
    expect(saved.token).toBe('saved-token');
  });

  it('replaces the existing token when the input is non-empty', () => {
    saveSettings({ baseUrl: 'https://tvhub.example', token: 'saved-token' });
    const saved = saveSettings({
      baseUrl: 'https://tvhub.example',
      token: resolveToken('new-token', loadSettings().token),
    });
    expect(saved.token).toBe('new-token');
  });

  it('uses the entered token when none is saved', () => {
    const saved = saveSettings({ baseUrl: 'https://tvhub.example', token: resolveToken('first-token', '') });
    expect(saved.token).toBe('first-token');
  });
});
