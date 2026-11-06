/**
 * Tracks every GPU-backed resource the scene creates (geometries, materials,
 * textures) so unmounting can release them all in one call.
 */

export interface Disposable {
  dispose(): void;
}

export class Own {
  private readonly items = new Set<Disposable>();

  add<T extends Disposable>(item: T): T {
    this.items.add(item);
    return item;
  }

  dispose(): void {
    this.items.forEach((item) => item.dispose());
    this.items.clear();
  }
}
