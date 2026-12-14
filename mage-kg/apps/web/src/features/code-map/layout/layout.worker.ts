import ELK from 'elkjs/lib/elk.bundled.js'
import { answerLayoutRequest } from './elkLayout'
import type { LayoutRequest, LayoutResponse } from './types'

// The worker's whole job: one request in, one answer out. `elk.bundled.js` runs ELK in this thread
// with no extra worker file, and is built into this chunk only: it is 1.4 MB, so it never loads
// with the page (see `bundle-budget.json`, `workers`).
const elk = new ELK()

// The page's own tsconfig has the DOM library, not the worker one: name the two things used.
const scope = self as unknown as {
  onmessage: ((event: MessageEvent<LayoutRequest>) => void) | null
  postMessage(message: LayoutResponse): void
}

scope.onmessage = async (event) => {
  scope.postMessage(await answerLayoutRequest(elk, event.data))
}
