/**
 * All demo timestamps are expressed relative to the moment the app loaded,
 * so the data always reads as "today" no matter when the prototype is opened.
 */
export const SEED_NOW = Date.now();

export const ago = (minutes: number) => new Date(SEED_NOW - minutes * 60_000).toISOString();

export const daysAgo = (days: number) => ago(days * 24 * 60);
