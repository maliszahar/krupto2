import type { Price } from './api';

export function freshnessLabel(price: Price | undefined): string {
  if (!price || price.status === 'UNAVAILABLE') return 'Немає даних';
  if (price.status === 'STALE') return `Застарілі · ${Math.round(price.local_receive_age_seconds ?? 0)} с`;
  return 'Час події невідомий';
}

export function freshnessTitle(price: Price | undefined): string {
  if (!price || price.status === 'UNAVAILABLE') return price?.error ?? 'Дані зараз недоступні.';
  if (price.status === 'STALE') return price.warning ?? 'Показано останню отриману відповідь; її актуальність не підтверджена.';
  return 'Binance відповів, але REST-відповідь не містить часу ринкової події. Точну актуальність ціни підтвердити неможливо.';
}
