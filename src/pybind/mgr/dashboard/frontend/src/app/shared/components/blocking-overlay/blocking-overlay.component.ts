import { ChangeDetectionStrategy, Component, inject } from '@angular/core';

import { LoadingModule } from 'carbon-components-angular';

import { BlockingOverlayService } from '~/app/shared/services/blocking-overlay.service';

@Component({
  selector: 'cd-blocking-overlay',
  templateUrl: './blocking-overlay.component.html',
  styleUrls: ['./blocking-overlay.component.scss'],
  changeDetection: ChangeDetectionStrategy.OnPush,
  standalone: true,
  imports: [LoadingModule]
})
export class BlockingOverlayComponent {
  protected readonly overlay = inject(BlockingOverlayService);
}
