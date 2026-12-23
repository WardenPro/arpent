// What Bombadil does on the demo site (the `bombadil` job of ci.yml): its
// default actions and properties, with two changes the defaults need here.
//
//     bombadil browser test --headless --cookie "arpent_session=…" \
//       http://127.0.0.1:8010/ e2e/bombadil.ts
//
// The import resolves inside the bombadil binary: nothing to install.
import { always, eventually } from '@antithesishq/bombadil'
import { type ActionTemplate, extract, weighted } from '@antithesishq/bombadil/browser'
import { defaultActions } from '@antithesishq/bombadil/browser/defaults'

export {
  noConsoleErrors,
  noHttpErrorCodes,
  noUncaughtExceptions,
  noUnhandledPromiseRejections,
} from '@antithesishq/bombadil/browser/defaults'

// « Se déconnecter » (AccountMenu.tsx) revokes the session: the rest of the
// run would then only ever see the login page.
const signsOut = (action: ActionTemplate) =>
  typeof action === 'object' &&
  'Click' in action &&
  /déconnecter/i.test(
    `${action.Click.fingerprint.accessibleName} ${action.Click.fingerprint.textContent}`,
  )

// The defaults wait only once in a row. A page still loading after that has
// nothing to click, and the run stops on « no actions available »: keep a
// rare « Wait » that is always possible.
export const exploration = weighted([
  [50, defaultActions.filter((action) => !signsOut(action))],
  [1, 'Wait'],
])

// Waiting must not hide a page that never comes: every screen of the site has
// something to click or type in, the login page included.
const usable = extract(
  (state) => state.document.querySelector('a[href], button, input, textarea') !== null,
)
export const neverStaysBlank = always(eventually(() => usable.current).within(30, 'seconds'))
