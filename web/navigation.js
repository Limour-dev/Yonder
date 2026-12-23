// Only the entry point wires destinations. Views need no imports from their callers.
export let show, childJobs, openEditor, list, showProfile;

export function bindNavigation(routes) {
  ({show, childJobs, openEditor, list, showProfile} = routes);
}
