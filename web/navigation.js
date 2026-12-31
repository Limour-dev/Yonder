// Only the entry point wires destinations. Views need no imports from their callers.
export let list, showProfile;

export function bindNavigation(routes) {
  ({list, showProfile} = routes);
}
