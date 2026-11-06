/**
 * A tiny, dependency-free channel between the forms and the 3D backdrop.
 *
 * The forms live in the main bundle while the scene is a lazily loaded chunk,
 * so they cannot import each other. A pulse carries no data (never anything
 * typed into a field); it only tells the scene that the person is busy, which
 * makes the hearth flare briefly.
 */

type Listener = () => void;

const listeners = new Set<Listener>();

export function pulseScene(): void {
  listeners.forEach((listener) => listener());
}

export function onScenePulse(listener: Listener): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}
