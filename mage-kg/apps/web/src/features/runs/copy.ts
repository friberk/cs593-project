// What a screen-reader user hears a scan step called. A step is named by the engine; its wording is
// decided here. An unknown name is spoken as itself, so a step a later engine adds still reads
// before it has copy.

// A Map, so a step named `constructor` is not mistaken for a built-in property.
const STEP_ACTIVITY = new Map<string, string>([
  ['list', 'listing files'],
  ['hash', 'hashing files'],
  ['index', 'indexing files'],
  ['pin', 'pinning the version'],
  ['candidates', 'finding components'],
  ['admit', 'checking the model'],
  ['publish', 'publishing the model'],
])

/** The step as something happening: `hashing files`. */
export function stepActivity(name: string): string {
  return STEP_ACTIVITY.get(name) ?? name
}

// What a step is called where it is listed (the run in the details card). The derive steps are the
// plan's Copy section, verbatim. An unknown name is shown as itself.
const STEP_LABEL = new Map<string, string>([
  ['list', 'List files'],
  ['hash', 'Hash files'],
  ['index', 'Index files'],
  ['pin', 'Pin the version'],
  ['candidates', 'Find components'],
  ['admit', 'Check the model'],
  ['publish', 'Publish'],
])

/** The step as a row of a run's list: `Find components`. */
export function stepLabel(name: string): string {
  return STEP_LABEL.get(name) ?? name
}

// The detail the engine writes for a stopped engine (`_STOPPED` in mage_core/usecases/runs.py) says
// what the status word says. It is matched by its exact wording, so another interrupted detail (a
// version that cannot resume the run) still shows. `copy.test.ts` pins the string, so a reworded
// engine message is noticed in review.
const RESTATED_DETAILS = new Map([
  ['interrupted', 'The engine stopped before the run finished.'],
])

/** An error's detail, or null when there is none or it only restates the error's own title. */
export function runErrorDetail(error: {
  type: string
  detail: string | null
}): string | null {
  return RESTATED_DETAILS.get(error.type) === error.detail ? null : error.detail
}
