import { Component, EventEmitter, Input, Output, ChangeDetectionStrategy } from '@angular/core';

@Component({
  selector: 'cd-side-panel',
  templateUrl: './side-panel.component.html',
  styleUrl: './side-panel.component.scss',
  changeDetection: ChangeDetectionStrategy.Eager,
  standalone: false
})
export class SidePanelComponent {
  @Input() expanded = false;
  @Input() headerText = '';
  @Input() overlay = true;
  @Input() size: 'sm' | 'md' | 'lg' | 'xl' | '2xl' | 'full' = 'lg';
  @Input() layer: 0 | 1 | 2;
  @Input() theme: 'white' | 'g10' | 'g90' | 'g100' | '';
  @Input() showCloseButton = true;
  // Disable the default content padding when the projected content manages its own layout.
  @Input() contentPadding = true;

  @Output() closed = new EventEmitter<void>();

  close() {
    this.closed.emit();
  }
}
