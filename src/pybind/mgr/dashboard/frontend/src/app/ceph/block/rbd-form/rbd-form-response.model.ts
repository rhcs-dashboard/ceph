import { RbdFormModel } from './rbd-form.model';
import { RbdParentModel } from './rbd-parent.model';
import { RbdSnapshotModel } from '../rbd-snapshot-list/rbd-snapshot.model';

export class RbdFormResponseModel extends RbdFormModel {
  features_name: string[];
  parent: RbdParentModel;
  snapshots?: RbdSnapshotModel[];
  primary?: boolean;
}
