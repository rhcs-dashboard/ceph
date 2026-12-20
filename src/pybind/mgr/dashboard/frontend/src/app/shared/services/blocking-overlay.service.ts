import { Injectable, computed, signal } from '@angular/core';

/**
 * Controls the full-page blocking overlay (see `cd-blocking-overlay`).
 * Calls to `start()` and `stop()` are counted, so the overlay stays visible
 * until every `start()` has been matched by a `stop()`.
 */
@Injectable({
  providedIn: 'root'
})
export class BlockingOverlayService {
  private readonly count = signal(0);
  private readonly _message = signal('');

  readonly active = computed(() => this.count() > 0);
  readonly message = this._message.asReadonly();

  start(message = ''): void {
    this._message.set(message);
    this.count.update((count) => count + 1);
  }

  stop(): void {
    this.count.update((count) => Math.max(0, count - 1));
    if (this.count() === 0) {
      this._message.set('');
    }
  }
}
