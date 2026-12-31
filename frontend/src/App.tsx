import { type ComponentType, lazy as reactLazy, Suspense } from 'react'
import { Navigate, Route, Routes, useLocation, useParams } from 'react-router-dom'
import {
  AgentRunRedirect,
  DeepInvestigationRunRedirect,
  FlakyCoachRedirect,
  IntelligenceRedirect,
  QuarantineRedirect,
  ReviewsRedirect,
  RunIntelligenceRedirect,
  UnmatchedPath,
} from '@/routing/legacyRedirects'
import AppLayout from '@/components/layout/AppLayout'
import ProtectedRoute from '@/components/auth/ProtectedRoute'
import LoadingSpinner from '@/components/ui/LoadingSpinner'
import { ErrorBoundary } from '@/components/ErrorBoundary'
import { useWebVitals } from '@/hooks/useWebVitals'
import { usePermissions } from '@/hooks/usePermissions'
import { DocumentTitleRouteKeyContext, useRouteDocumentTitle } from '@/hooks/useDocumentTitle'
import { useAuthStore } from '@/store/authStore'
import { CHUNK_RELOAD_FLAG, lazyWithRetry } from '@/utils/lazyWithRetry'

// ``lazyWithRetry`` (a stale-chunk failure reloads the page once) lives in
// ``utils/lazyWithRetry`` so the report pages' lazy sections share it.
// Aliased to the original name so the existing ``lazy(() => import(...))``
// call sites below pick up the retry behaviour without per-site edits.
const lazy = lazyWithRetry as typeof reactLazy

// /login loads on demand too (W33: React 19.3 took the eager bundle past its
// budget in scripts/check-bundle-budget.mjs, and most loads are signed in and
// never show it). A load with no stored session starts fetching it here, while
// the app boots, so a signed-out first paint waits on no extra round trip.
const loadLoginPage = () => import('@/pages/LoginPage')
const LoginPage = lazy(loadLoginPage)
if (!useAuthStore.getState().token) {
  void loadLoginPage().catch(() => {
    /* the route's lazyWithRetry reports or retries a failed chunk */
  })
}
// These two are visited once (a forced password change, the SSO return), so
// they load on demand rather than with every route.
const ResetPasswordPage = lazy(() => import('@/pages/ResetPasswordPage'))
const SSOCallbackPage = lazy(() => import('@/pages/SSOCallbackPage'))
// W17b ADM-01 / ADM-02: public one-time-link pages, visited once each.
const AcceptInvitePage = lazy(() => import('@/pages/AcceptInvitePage'))
const ForgotPasswordPage = lazy(() => import('@/pages/ForgotPasswordPage'))
const ResetPasswordConfirmPage = lazy(() => import('@/pages/ResetPasswordConfirmPage'))

// Lazy: it fetches the suites (the other redirects are eager and dependency-free).
const SuiteByNameRedirect = lazy(() => import('@/routing/SuiteByNameRedirect'))
const OverviewPage = lazy(() => import('@/pages/OverviewPage'))
const ActivityPage = lazy(() => import('@/pages/ActivityPage'))
const RunsPage = lazy(() => import('@/pages/RunsPage'))
const RunDetailPage = lazy(() => import('@/pages/RunDetailPage'))
const TestCasePage = lazy(() => import('@/pages/TestCasePage'))
const CoveragePage = lazy(() => import('@/pages/CoveragePage'))
const SuitesPage = lazy(() => import('@/pages/SuitesPage'))
const SuiteCasesPage = lazy(() => import('@/pages/SuiteCasesPage'))
const CanonicalDetailPage = lazy(() => import('@/pages/CanonicalDetailPage'))
const FailureAnalysisPage = lazy(() => import('@/pages/FailureAnalysisPage'))
const TrendsPage = lazy(() => import('@/pages/TrendsPage'))
const DefectsPage = lazy(() => import('@/pages/DefectsPage'))
const SearchPage = lazy(() => import('@/pages/SearchPage'))
const ProjectsPage = lazy(() => import('@/pages/ProjectsPage'))
const SettingsPage = lazy(() => import('@/pages/SettingsPage'))
const NotificationsPage = lazy(() => import('@/pages/settings/NotificationsPage'))
const MyNotificationsPage = lazy(() => import('@/pages/settings/MyNotificationsPage'))
const TeamChannelsPage = lazy(() => import('@/pages/settings/TeamChannelsPage'))
const PersonalKeysPage = lazy(() => import('@/pages/settings/PersonalKeysPage'))
const MyAssistantsPage = lazy(() => import('@/pages/settings/MyAssistantsPage'))
const AIConfigPage = lazy(() => import('@/pages/settings/AIConfigPage'))
const ReviewGatePage = lazy(() => import('@/pages/settings/ReviewGatePage'))
const IntegrationsSettingsPage = lazy(() => import('@/pages/settings/IntegrationsPage'))
const StoragePage = lazy(() => import('@/pages/settings/StoragePage'))
const DigestsPage = lazy(() => import('@/pages/settings/DigestsPage'))
const IntegrationHealthPage = lazy(() => import('@/pages/settings/IntegrationHealthPage'))
const SystemHealthPage = lazy(() => import('@/pages/settings/SystemHealthPage'))
const AuditDashboardPage = lazy(() => import('@/pages/settings/AuditDashboardPage'))
const AIEvalDashboardPage = lazy(() => import('@/pages/settings/AIEvalDashboardPage'))
const PerformancePage = lazy(() => import('@/pages/settings/PerformancePage'))
const SSOSettingsPage = lazy(() => import('@/pages/settings/SSOSettingsPage'))
// /agents loads the pipeline compute graph (see AgentStatusPage.tsx +
// components/agents/computeGraph/*).
const AgentStatusPage = lazy(() => import('@/pages/AgentStatusPage'))
const WorkflowEditorPage = lazy(() => import('@/pages/WorkflowEditorPage'))
const DeepInvestigationPage = lazy(() => import('@/pages/DeepInvestigationPage'))
const ReleaseGatePage = lazy(() => import('@/pages/ReleaseGatePage'))
const TestManagementPage = lazy(() => import('@/pages/TestManagementPage'))
const LiveExecutionPage = lazy(() => import('@/pages/LiveExecutionPage'))
const ReleasesPage = lazy(() => import('@/pages/ReleasesPage'))
const ReleaseAttributionRulesPage = lazy(() => import('@/pages/ReleaseAttributionRulesPage'))
const UserManagementPage = lazy(() => import('@/pages/UserManagementPage'))
const FlakyTestsPage = lazy(() => import('@/pages/FlakyTestsPage'))
const OnboardingPage = lazy(() => import('@/pages/OnboardingPage'))
const DocsPage = lazy(() => import('@/pages/DocsPage'))
const ValueMetricsPage = lazy(() => import('@/pages/ValueMetricsPage'))
const PolicyEditorPage = lazy(() => import('@/pages/PolicyEditorPage'))
const OwnershipEditorPage = lazy(() => import('@/pages/OwnershipEditorPage'))
const ProfilePage = lazy(() => import('@/pages/settings/ProfilePage'))
const SeedDataPage = lazy(() => import('@/pages/settings/SeedDataPage'))
const FeatureFlagsPage = lazy(() => import('@/pages/settings/FeatureFlagsPage'))
const BillingPage = lazy(() => import('@/pages/settings/BillingPage'))
const GitHubIntegrationPage = lazy(() => import('@/pages/settings/GitHubIntegrationPage'))
const GitLabIntegrationPage = lazy(() => import('@/pages/settings/GitLabIntegrationPage'))
const OutboundWebhooksPage = lazy(() => import('@/pages/settings/OutboundWebhooksPage'))
const ApiKeysPage = lazy(() => import('@/pages/settings/ApiKeysPage'))
const ProjectDataPage = lazy(() => import('@/pages/settings/ProjectDataPage'))
const RetentionPage = lazy(() => import('@/pages/settings/RetentionPage'))
const ExpectedRunsPage = lazy(() => import('@/pages/settings/ExpectedRunsPage'))
const TestCaseFieldsPage = lazy(() => import('@/pages/settings/TestCaseFieldsPage'))
const MfaPolicyPage = lazy(() => import('@/pages/settings/MfaPolicyPage'))
const AssistantsPage = lazy(() => import('@/pages/settings/AssistantsPage'))
const AIAgentsPage = lazy(() => import('@/pages/settings/AIAgentsPage'))
const AgentActivityPage = lazy(() => import('@/pages/settings/AgentActivityPage'))
const RunComparePage = lazy(() => import('@/pages/RunComparePage'))
const MyFailuresPage = lazy(() => import('@/pages/MyFailuresPage'))
const SummaryReportPage = lazy(() => import('@/pages/SummaryReportPage'))
const ChatPage = lazy(() => import('@/pages/ChatPage'))
const ExplorePage = lazy(() => import('@/pages/ExplorePage'))
const McpWriteApprovalPage = lazy(() => import('@/pages/McpWriteApprovalPage'))
const OAuthAuthorizePage = lazy(() => import('@/pages/OAuthAuthorizePage'))

// The chart gallery (`/__charts`) is the visual-regression harness's subject
// and exists in DEVELOPMENT builds only. `import.meta.env.DEV` is a build-time
// constant, so in production both this import and the route below fold away
// and no gallery chunk is emitted (`npm run check:bundle` + a grep of dist/ for
// `data-gallery-item` prove it). It sits outside ProtectedRoute/AppLayout on
// purpose: CI's e2e job has no backend to log in to. Plain `reactLazy`, not
// the retry wrapper: there is no deploy for a dev-only chunk to go stale
// against, and the routed-page guards (routedPagesErrorState, routeScope
// ratchet) enumerate PRODUCT pages by the `lazy` + page-import shape above.
// This is not a product page, so it is deliberately not written that way.
const ChartGalleryPage = import.meta.env.DEV
  ? reactLazy(() => import('@/pages/dev/ChartGalleryPage'))
  : null
// `/__primitives` — the UI-primitives gallery (VIZ-109), the subject of
// `tests/ci-e2e/primitives.spec.ts`. Same DEV-only guard and plain
// `reactLazy` as the chart gallery above, for the same reasons.
const PrimitivesPage = import.meta.env.DEV
  ? reactLazy(() => import('@/pages/dev/PrimitivesPage'))
  : null
// `/__ux-primitives` — the UX redesign's primitives (P0), the subject of
// `tests/visual/ux-primitives.visual.spec.ts`. Same DEV-only guard.
const UxPrimitivesPage = import.meta.env.DEV
  ? reactLazy(() => import('@/pages/dev/UxPrimitivesPage'))
  : null

type AppRoute = {
  path: string
  component: ComponentType
  /** A management route a QA engineer may read too (D-118: Releases). */
  releases?: true
}

const appRoutes: AppRoute[] = [
  { path: 'overview', component: OverviewPage },
  { path: 'getting-started', component: OnboardingPage },
  { path: 'docs', component: DocsPage },
  // Deep link to one documentation topic. Without this, /docs/flaky 404s and
  // no section of the guide can be linked to from an issue, a chat message or
  // another page.
  { path: 'docs/:docId', component: DocsPage },
  { path: 'value-metrics', component: ValueMetricsPage },
  // UX redesign P4: the old URLs of merged pages redirect (routing/legacyRedirects).
  { path: 'intelligence', component: IntelligenceRedirect },
  { path: 'runs', component: RunsPage },
  { path: 'runs/compare', component: RunComparePage },
  { path: 'runs/:runId', component: RunDetailPage },
  { path: 'runs/:runId/intelligence', component: RunIntelligenceRedirect },
  { path: 'runs/:runId/tests/:testId', component: TestCasePage },
  { path: 'coverage', component: CoveragePage },
  { path: 'coverage/suite', component: SuiteByNameRedirect },
  { path: 'suites', component: SuitesPage },
  { path: 'suites/:suiteId', component: SuiteCasesPage },
  { path: 'canonical-test-cases/:canonicalId', component: CanonicalDetailPage },
  { path: 'failures', component: FailureAnalysisPage },
  { path: 'trends', component: TrendsPage },
  // VIZ-505: small multiples over chart-data. The Explorer tab is always
  // shown; the advanced-charts rollout flags are retired.
  { path: 'explore', component: ExplorePage },
  { path: 'defects', component: DefectsPage },
  { path: 'search', component: SearchPage },
  // Ask-AI chat (US-2.1). The Sidebar entry is gated on the ask_ai_chat
  // feature flag + a non-rules AI mode; the route itself stays registered so
  // a direct URL renders the page's own "switch mode" guidance instead of 404.
  { path: 'chat', component: ChatPage },
  { path: 'agents', component: AgentStatusPage },
  { path: 'agents/run/:runId', component: AgentRunRedirect },
  { path: 'agents/workflows', component: WorkflowEditorPage },
  { path: 'deep-investigate', component: DeepInvestigationPage },
  { path: 'deep-investigate/:runId', component: DeepInvestigationRunRedirect },
  { path: 'release-gate', component: ReleaseGatePage },
  { path: 'release-gate/:runId', component: ReleaseGatePage },
  // W11 REL-09: every role READS a project's attribution rules (a QA lead also
  // writes them).
  // React Router ranks this static path above `releases/:releaseId`.
  { path: 'releases/attribution-rules', component: ReleaseAttributionRulesPage },
  { path: 'flaky', component: FlakyTestsPage },
  { path: 'flaky-coach', component: FlakyCoachRedirect },
  { path: 'quarantine', component: QuarantineRedirect },
  { path: 'reviews', component: ReviewsRedirect },
  { path: 'test-management', component: TestManagementPage },
  { path: 'live', component: LiveExecutionPage },
  { path: 'my-failures', component: MyFailuresPage },
  { path: 'reports/summary', component: SummaryReportPage },
  // Locator-only handoff from MCP; no navigation item and no approval proof in the URL.
  { path: 'mcp-approvals/:approvalId', component: McpWriteApprovalPage },
  // Profile is accessible to ALL authenticated roles
  { path: 'settings/profile', component: ProfilePage },
  // Personal notification preferences: every role (UX redesign P1).
  { path: 'settings/my-notifications', component: MyNotificationsPage },
  // Issue 967: a digest subscription belongs to the person who makes it, so every role has the page.
  { path: 'settings/digests', component: DigestsPage },
  // P5: a person's own API keys, for every role that may own one (QA engineer+;
  // the page tells a lower role it cannot). It was a tab of /users (QA lead+).
  { path: 'settings/my-api-keys', component: PersonalKeysPage },
  // Issue 990: a person connects their own assistant here, in every role (signing in needs no API key).
  { path: 'settings/my-assistants', component: MyAssistantsPage },
  // W23a TRND-03: a project's expected runs. Every role READS them (the API's reads are any member's) and a
  // QA lead edits, so the route is here (the REL-09 precedent); the settings item is QA lead+ (settingsNav).
  { path: 'settings/expected-runs', component: ExpectedRunsPage },
  // TM-6 L3 / L5: every role reads a project's test case fields and templates; who may change them the page asks.
  { path: 'settings/test-case-fields', component: TestCaseFieldsPage },
]

/**
 * Routes restricted to QA_LEAD and ADMIN roles. D-118 (owner decision 4):
 * QA engineers READ releases too (the page hides its writes below QA lead);
 * viewers and testers are redirected, as before.
 */
const managementRoutes: AppRoute[] = [
  { path: 'releases', component: ReleasesPage, releases: true },
  { path: 'releases/:releaseId', component: ReleasesPage, releases: true },
  { path: 'projects', component: ProjectsPage },
  { path: 'activity', component: ActivityPage },
  { path: 'users', component: UserManagementPage },
  { path: 'settings', component: SettingsPage },
  { path: 'settings/notifications', component: NotificationsPage },
  // UX redesign P5: a team's notification channel, out of Ownership.
  { path: 'settings/team-channels', component: TeamChannelsPage },
  { path: 'settings/ai', component: AIConfigPage },
  // W23c AGT-10: the instance review-gate date. Admin-only content (the API answers anyone else 403); a QA lead
  // who opens the URL is told who can change it, and the page reads nothing for them.
  { path: 'settings/review-gate', component: ReviewGatePage },
  { path: 'settings/integrations', component: IntegrationsSettingsPage },
  { path: 'settings/storage', component: StoragePage },
  { path: 'settings/sso', component: SSOSettingsPage },
  { path: 'settings/integration-health', component: IntegrationHealthPage },
  // Admin-only content (its admin reads answer anyone else 403); a QA lead who opens the URL is told who can
  // open it, and the page reads nothing for them.
  { path: 'settings/system-health', component: SystemHealthPage },
  { path: 'settings/audit', component: AuditDashboardPage },
  { path: 'settings/ai-eval', component: AIEvalDashboardPage },
  { path: 'settings/performance', component: PerformancePage },
  { path: 'settings/seed-data', component: SeedDataPage },
  { path: 'settings/feature-flags', component: FeatureFlagsPage },
  { path: 'settings/billing', component: BillingPage },
  { path: 'settings/github', component: GitHubIntegrationPage },
  { path: 'settings/gitlab', component: GitLabIntegrationPage },
  { path: 'settings/webhooks', component: OutboundWebhooksPage },
  { path: 'settings/api-keys', component: ApiKeysPage },
  { path: 'settings/project-data', component: ProjectDataPage },
  { path: 'settings/retention', component: RetentionPage },
  { path: 'settings/mfa-policy', component: MfaPolicyPage },
  { path: 'settings/assistants', component: AssistantsPage },
  { path: 'settings/ai-agents', component: AIAgentsPage },
  { path: 'settings/agent-activity', component: AgentActivityPage },
  { path: 'policies', component: PolicyEditorPage },
  // NO static 'policies/new' route. React Router ranks a static segment
  // above a dynamic one, so registering it captured /policies/new with
  // NO policyId param — and PolicyEditorPage derives
  // `listMode = isNew && !policyId`, so the page rendered the LIST.
  // "New Policy" navigated to /policies/new and landed back on the list,
  // making policy creation unreachable through the UI. The component is
  // written for `policyId === 'new'`, which only this dynamic route
  // produces.
  { path: 'policies/:policyId', component: PolicyEditorPage },
  { path: 'ownership', component: OwnershipEditorPage },
]

function RouteFallback() {
  return (
    <div className="flex h-64 items-center justify-center">
      <LoadingSpinner size="lg" />
    </div>
  )
}

function RouteErrorFallback({ error }: { error: Error }) {
  // Detect the "stale chunk after deploy" case so we render a clear
  // explanation instead of the generic message. The ``lazyWithRetry``
  // wrapper above already auto-reloads on first occurrence; if we
  // reach this fallback it means the reload already fired and the
  // chunk is STILL missing — usually a network blip, not a deploy.
  const isStaleChunk = (() => {
    const msg = error.message || ''
    return (
      msg.includes('Failed to fetch dynamically imported module') ||
      msg.includes('Loading chunk') ||
      msg.includes('Loading CSS chunk') ||
      /import\(\)/i.test(msg)
    )
  })()
  return (
    <div className="mx-auto max-w-2xl p-8">
      <h2 className="mb-2 text-lg font-semibold text-[var(--color-text)]">
        {isStaleChunk ? 'This page is out of date.' : 'Something went wrong loading this page.'}
      </h2>
      <p className="mb-4 text-sm text-[var(--color-text-secondary)]">
        {isStaleChunk
          ? 'Reload to get the latest version.'
          : error.message || 'Go back or reload to try again.'}
      </p>
      <button
        type="button"
        onClick={() => {
          // Clear the chunk-reload guard so the reload is treated as
          // a fresh chance, not a retry against the same broken state.
          try { sessionStorage.removeItem(CHUNK_RELOAD_FLAG) } catch { /* noop */ }
          window.location.reload()
        }}
        className="rounded border border-[var(--color-border)] bg-[var(--color-bg-secondary)] px-3 py-1.5 text-sm hover:bg-[var(--color-bg-hover)]"
      >
        Reload
      </button>
    </div>
  )
}

function renderLazyRoute(Component: ComponentType) {
  // ErrorBoundary wraps each lazy route so a render-phase throw in one page
  // cannot blank the whole app shell — the rest of the navigation stays live.
  return (
    <ErrorBoundary fallback={(error) => <RouteErrorFallback error={error} />}>
      <Suspense fallback={<RouteFallback />}>
        <Component />
      </Suspense>
    </ErrorBoundary>
  )
}

/**
 * Route guard: management pages (Projects, Users, Settings) need QA_LEAD or
 * ADMIN; `releases` (D-118) needs QA_ENGINEER. Anyone else goes to the overview,
 * or from one release's page to the gate page, which shows its verdict.
 */
function RoleGuard({ children, releases }: { children: React.ReactNode; releases?: boolean }) {
  const { canAccessManagement, canReadReleases } = usePermissions()
  const { releaseId } = useParams()
  if (releases ? canReadReleases : canAccessManagement) return <>{children}</>
  // A link to one release (an email, a chat message) opens its verdict, which every member may read.
  return <Navigate to={releaseId ? `/release-gate?release=${encodeURIComponent(releaseId)}` : '/overview'} replace />
}

/**
 * Invitation links handed out before W17b were `/register?token=…&email=…`. Never delete a route:
 * forward to the accept page with the token moved into the fragment (the email is dropped).
 */
function LegacyInviteRedirect() {
  const { search } = useLocation()
  const token = new URLSearchParams(search).get('token')
  return <Navigate replace to={token ? { pathname: '/accept-invite', hash: `token=${encodeURIComponent(token)}` } : '/login'} />
}

export default function App() {
  useWebVitals()
  const documentTitleRouteKey = useRouteDocumentTitle()

  return (
    <DocumentTitleRouteKeyContext.Provider value={documentTitleRouteKey}>
    <Routes>
      <Route path="/login" element={renderLazyRoute(LoginPage)} />
      {/* Public: the browser arrives from the identity provider before it has a session. */}
      <Route path="/sso/callback" element={renderLazyRoute(SSOCallbackPage)} />
      {/* Public (W17b): the invitee has no account; a reset link is used signed out. Tokens ride in the fragment. */}
      <Route path="/accept-invite" element={renderLazyRoute(AcceptInvitePage)} />
      <Route path="/register" element={<LegacyInviteRedirect />} />
      <Route path="/forgot-password" element={renderLazyRoute(ForgotPasswordPage)} />
      <Route path="/reset-password/confirm" element={renderLazyRoute(ResetPasswordConfirmPage)} />
      {import.meta.env.DEV && ChartGalleryPage && (
        <Route path="/__charts" element={renderLazyRoute(ChartGalleryPage)} />
      )}
      {import.meta.env.DEV && PrimitivesPage && (
        <Route path="/__primitives" element={renderLazyRoute(PrimitivesPage)} />
      )}
      {import.meta.env.DEV && UxPrimitivesPage && (
        <Route path="/__ux-primitives" element={renderLazyRoute(UxPrimitivesPage)} />
      )}
      <Route element={<ProtectedRoute />}>
        <Route path="/reset-password" element={renderLazyRoute(ResetPasswordPage)} />
        {/* An assistant's sign-in request (OAuth): one question to a signed-in person, without the app's navigation. */}
        <Route path="/oauth/authorize" element={renderLazyRoute(OAuthAuthorizePage)} />
        <Route path="/*" element={<AppLayout />}>
          <Route index element={<Navigate to="/overview" replace />} />
          {appRoutes.map(({ path, component }) => (
            <Route key={path} path={path} element={renderLazyRoute(component)} />
          ))}
          {managementRoutes.map(({ path, component: Component, releases }) => (
            <Route
              key={path}
              path={path}
              element={
                <RoleGuard releases={releases}>
                  {renderLazyRoute(Component)}
                </RoleGuard>
              }
            />
          ))}
          {/* HON-09: an unknown path is "Page not found" inside the shell, with
              the URL as typed; `/audit` (linked, never routed) forwards to
              Activity. It used to redirect every unknown path to /overview. */}
          <Route path="*" element={renderLazyRoute(UnmatchedPath)} />
        </Route>
        <Route path="*" element={<Navigate to="/overview" replace />} />
      </Route>
    </Routes>
    </DocumentTitleRouteKeyContext.Provider>
  )
}
