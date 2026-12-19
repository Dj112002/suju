/**
 * The menu-bar icon (macOS) / system-tray icon (Windows) and its menu.
 * This is the only way to quit SuJu, so it is always there.
 */
import { Menu, Tray, nativeImage, type MenuItemConstructorOptions } from 'electron';
import path from 'node:path';
import { CATEGORY_LABELS, MESSAGE_CATEGORIES } from '../shared/brain/catalogue';
import { COATS, EYES } from '../shared/coats';
import { formatUsd } from '../shared/format';
import type { DesktopSettings } from '../shared/settings';
import { CANT_REACH, shownSummary, type SpendState } from '../shared/spend';

/** Everything the menu shows. */
export interface TrayModel {
  settings: DesktopSettings;
  spend: SpendState;
  mood: string;
  petVisible: boolean;
  /** start SuJu when you log in; null = not available (development build) */
  openAtLogin: boolean | null;
}

/** What the menu items do (main.ts fills these in). */
export interface TrayActions {
  toggleVisible(): void;
  updateSettings(patch: Partial<DesktopSettings>): void;
  /** open the website's Settings page in the browser */
  openWebsiteSettings(): void;
  /** open the website (dashboard) in the browser */
  openDashboard(): void;
  setOpenAtLogin(on: boolean): void;
  sayHi(): void;
  quit(): void;
}

export function createTray(assetsDir: string): Tray {
  // macOS: a black "Template" image that the system recolours for light/dark menu bars.
  // Windows: a colour icon.
  const file = process.platform === 'darwin' ? 'trayTemplate.png' : 'tray-color.png';
  const image = nativeImage.createFromPath(path.join(assetsDir, file));
  if (process.platform === 'darwin') image.setTemplateImage(true);
  const tray = new Tray(image);
  tray.setToolTip('SuJu');
  return tray;
}

/** One line like "happy · $23.10 left · demo data" */
export function statusLine(model: TrayModel): string {
  const parts = [model.petVisible ? model.mood : 'hidden'];
  if (model.settings.mode === 'normal') return [...parts, 'companion mode'].join(' · '); // no money
  const left = shownSummary(model.spend)?.leftUsd; // never stale numbers
  if (left !== undefined && left !== null) parts.push(`${formatUsd(left)} left`);
  if (model.spend.kind === 'mock') parts.push('demo data');
  else if (model.spend.status === 'offline') parts.push(CANT_REACH);
  else parts.push(model.spend.status === 'live' ? 'live' : 'connecting…');
  return parts.join(' · ');
}

export function updateTray(tray: Tray, model: TrayModel, actions: TrayActions): void {
  const s = model.settings;
  const set = (patch: Partial<DesktopSettings>) => () => actions.updateSettings(patch);
  // With real data, colours / wander / topics / quiet hours come from the website
  // (src/main/websiteSync.ts), so the menu sends you there instead of changing them here.
  const fromWebsite = s.dataSource.kind === 'http';

  const template: MenuItemConstructorOptions[] = [
    { label: `SuJu · ${statusLine(model)}`, enabled: false },
    { type: 'separator' },
    {
      label: model.petVisible ? 'Hide SuJu' : 'Show SuJu',
      click: () => actions.toggleVisible(),
    },
    {
      label: 'Say hi',
      enabled: model.petVisible,
      click: () => actions.sayHi(),
    },
    {
      type: 'checkbox',
      label: 'Pin in place',
      checked: s.pinned,
      click: set({ pinned: !s.pinned }),
    },
    ...(fromWebsite
      ? []
      : [
          {
            type: 'checkbox' as const,
            label: 'Wander around',
            checked: s.wander,
            click: set({ wander: !s.wander }),
          },
        ]),
    { type: 'separator' },
    ...(fromWebsite
      ? [
          {
            label: 'Colours, speech & quiet hours… (website)',
            click: () => actions.openWebsiteSettings(),
          },
        ]
      : localLookItems(s, set)),
    {
      label: 'Size',
      submenu: [
        { label: 'Small', size: 110 },
        { label: 'Medium', size: 150 },
        { label: 'Large', size: 200 },
      ].map((option) => ({
        type: 'radio' as const,
        label: option.label,
        checked: s.petSize === option.size,
        click: set({ petSize: option.size }),
      })),
    },
    {
      label: 'Data',
      submenu: [
        {
          type: 'radio',
          label: 'Demo data (made up)',
          checked: s.dataSource.kind === 'mock',
          click: set({ dataSource: { ...s.dataSource, kind: 'mock' } }),
        },
        {
          type: 'radio',
          label: `Real data: SuJu backend (127.0.0.1:${s.dataSource.port})`,
          checked: s.dataSource.kind === 'http',
          click: set({ dataSource: { ...s.dataSource, kind: 'http' } }),
        },
      ],
    },
    { type: 'separator' },
    { label: 'Open dashboard', click: () => actions.openDashboard() },
    ...(model.openAtLogin === null
      ? []
      : [
          {
            type: 'checkbox' as const,
            label: 'Open at login',
            checked: model.openAtLogin,
            click: () => actions.setOpenAtLogin(!model.openAtLogin),
          },
        ]),
    { type: 'separator' },
    { label: 'Quit SuJu', click: () => actions.quit() },
  ];

  tray.setContextMenu(Menu.buildFromTemplate(template));
  tray.setToolTip(`SuJu · ${statusLine(model)}`);
}

/** Colours and speech items for demo data (no website to follow). */
function localLookItems(
  s: DesktopSettings,
  set: (patch: Partial<DesktopSettings>) => () => void,
): MenuItemConstructorOptions[] {
  return [
    {
      label: 'Coat',
      submenu: COATS.map((coat) => ({
        type: 'radio' as const,
        label: coat.label,
        checked: s.coatId === coat.id,
        click: set({ coatId: coat.id, colors: null }),
      })),
    },
    {
      label: 'Eyes',
      submenu: EYES.map((eye) => ({
        type: 'radio' as const,
        label: eye.label,
        checked: s.eyesId === eye.id,
        click: set({ eyesId: eye.id, colors: null }),
      })),
    },
    {
      label: 'Speech bubbles',
      submenu: [
        ...MESSAGE_CATEGORIES.map((category) => ({
          type: 'checkbox' as const,
          label: CATEGORY_LABELS[category],
          checked: s.messageCategories[category],
          click: set({
            messageCategories: {
              ...s.messageCategories,
              [category]: !s.messageCategories[category],
            },
          }),
        })),
        { type: 'separator' as const },
        {
          type: 'checkbox' as const,
          label: `Quiet hours (${s.quietHours.start}–${s.quietHours.end})`,
          checked: s.quietHours.enabled,
          click: set({
            quietHours: { ...s.quietHours, enabled: !s.quietHours.enabled },
          }),
        },
      ],
    },
  ];
}
