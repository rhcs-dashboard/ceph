import {
  Component,
  ElementRef,
  HostListener,
  inject,
  ChangeDetectionStrategy
} from '@angular/core';

import { NotificationService } from '~/app/shared/services/notification.service';

@Component({
  selector: 'cd-notification-panel',
  templateUrl: './notification-panel.component.html',
  styleUrls: ['./notification-panel.component.scss'],
  changeDetection: ChangeDetectionStrategy.Eager,
  standalone: false
})
export class NotificationPanelComponent {
  private elementRef = inject(ElementRef);
  private notificationService = inject(NotificationService);

  @HostListener('document:click', ['$event.target'])
  onClickOutside(target: EventTarget): void {
    if (
      !this.elementRef.nativeElement.contains(target) &&
      !(target as HTMLElement).closest('[data-testid="header-notification-icon"]')
    ) {
      this.notificationService.setPanelState(false);
    }
  }

  @HostListener('document:keydown.escape')
  onEscape(): void {
    this.notificationService.setPanelState(false);
  }
}
