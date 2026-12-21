import {
  Component,
  EventEmitter,
  Input,
  Output,
  ViewEncapsulation,
  ChangeDetectionStrategy
} from '@angular/core';

import { ICON_TYPE, IconSize } from '~/app/shared/enum/icons.enum';

@Component({
  selector: 'cd-clickable-tile',
  templateUrl: './clickable-tile.component.html',
  styleUrls: ['./clickable-tile.component.scss'],
  encapsulation: ViewEncapsulation.None,
  changeDetection: ChangeDetectionStrategy.Eager,
  standalone: false
})
export class ClickableTileComponent {
  @Input({ required: true }) title!: string;
  @Input({ required: true }) description!: string;
  @Input({ required: true }) icon!: keyof typeof ICON_TYPE;
  readonly iconSize = IconSize;

  @Output() tileClick = new EventEmitter<void>();
}
