import { STORAGE_KEYS, loadLocalJson, saveLocalJson } from './local-prefs';

export type BrowserNotificationState = NotificationPermission | 'unsupported';

export function getBrowserNotificationPermission(): BrowserNotificationState {
  if (typeof window === 'undefined' || !('Notification' in window)) {
    return 'unsupported';
  }
  return Notification.permission;
}

export async function requestBrowserNotificationPermission(): Promise<BrowserNotificationState> {
  if (typeof window === 'undefined' || !('Notification' in window)) {
    return 'unsupported';
  }
  try {
    return await Notification.requestPermission();
  } catch {
    return Notification.permission;
  }
}

export function isRacingBrowserNotificationsEnabled(): boolean {
  return Boolean(loadLocalJson<boolean>(STORAGE_KEYS.RACING_BROWSER_NOTIFICATIONS, false));
}

export function setRacingBrowserNotificationsEnabled(enabled: boolean): void {
  saveLocalJson<boolean>(STORAGE_KEYS.RACING_BROWSER_NOTIFICATIONS, enabled);
}

/**
 * Dispatch an OS / browser notification via the active Service Worker when
 * available so Android Chrome / installed PWAs honor App info -> Notifications
 * settings (sound, vibration, badge, lock-screen display, and tap-to-open).
 */
export async function sendAppNotification(
  title: string,
  body: string,
  tag: string,
  url = '/',
): Promise<boolean> {
  if (getBrowserNotificationPermission() !== 'granted') return false;
  const options: NotificationOptions & { renotify?: boolean; vibrate?: number[] } = {
    body,
    tag,
    icon: '/assets/icons/icon-192x192.png',
    badge: '/assets/icons/icon-192x192.png',
    silent: false,
    renotify: true,
    vibrate: [120, 60, 120],
    data: { url },
  };
  try {
    if (typeof navigator !== 'undefined' && 'serviceWorker' in navigator) {
      const reg = await navigator.serviceWorker.getRegistration();
      if (reg && typeof reg.showNotification === 'function') {
        await reg.showNotification(title, options);
        return true;
      }
    }
    new Notification(title, options);
    return true;
  } catch {
    return false;
  }
}
