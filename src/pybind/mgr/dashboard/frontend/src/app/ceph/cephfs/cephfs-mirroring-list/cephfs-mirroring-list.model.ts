import { ICON_TYPE } from '~/app/shared/enum/icons.enum';

export interface MirroringJumpInTile {
  title: string;
  description: string;
  icon: keyof typeof ICON_TYPE;
  action: () => void;
}
