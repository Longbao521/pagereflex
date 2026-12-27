// Release builders compile once per target. Installing the packed artifact never runs Cargo.
import { accessSync, chmodSync, constants, copyFileSync, mkdirSync } from 'node:fs';
import { join } from 'node:path';

const target = join('native', process.platform + '-' + process.arch);
const source = 'target/release/pagereflex';
try {
  accessSync(source, constants.X_OK);
} catch {
  throw new Error('Build the host core with cargo build --release --locked before packing.');
}
mkdirSync(target, {recursive: true});
copyFileSync(source, join(target, 'pagereflex'));
chmodSync(join(target, 'pagereflex'), 0o755);
