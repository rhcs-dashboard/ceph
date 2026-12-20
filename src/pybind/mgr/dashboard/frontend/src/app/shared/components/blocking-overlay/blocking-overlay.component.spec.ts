import { ComponentFixture, TestBed } from '@angular/core/testing';

import { BlockingOverlayService } from '~/app/shared/services/blocking-overlay.service';
import { BlockingOverlayComponent } from './blocking-overlay.component';

describe('BlockingOverlayComponent', () => {
  let fixture: ComponentFixture<BlockingOverlayComponent>;
  let service: BlockingOverlayService;

  beforeEach(() => {
    TestBed.configureTestingModule({ imports: [BlockingOverlayComponent] });
    fixture = TestBed.createComponent(BlockingOverlayComponent);
    service = TestBed.inject(BlockingOverlayService);
    fixture.detectChanges();
  });

  const overlay = () => fixture.nativeElement.querySelector('.cd-blocking-overlay');

  it('should not render while inactive', () => {
    expect(overlay()).toBeNull();
  });

  it('should render the loading overlay with a message while active', () => {
    service.start('Reconnecting...');
    fixture.detectChanges();
    expect(overlay()).toBeTruthy();
    expect(overlay().querySelector('cds-loading')).toBeTruthy();
    expect(overlay().textContent).toContain('Reconnecting...');
  });

  it('should stay visible until every start() has been stopped', () => {
    service.start('a');
    service.start('b');
    service.stop();
    fixture.detectChanges();
    expect(overlay()).toBeTruthy();
    service.stop();
    fixture.detectChanges();
    expect(overlay()).toBeNull();
  });

  it('should not go negative on extra stop() calls', () => {
    service.stop();
    service.start();
    fixture.detectChanges();
    expect(overlay()).toBeTruthy();
  });
});
