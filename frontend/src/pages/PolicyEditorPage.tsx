/**
 * Release-gate policies: the list (`/policies`) and the editor
 * (`/policies/new`, `/policies/:policyId`).
 *
 * UX redesign P5 (items 6 and 4): the editor is the decision rules a release
 * is held to, so those stay open — metadata, the GO / NO_GO thresholds, the
 * pass-rate bands, the rules. The tuning behind them (hard caps, failure-kind
 * weighting, dimension weights) is in collapsed `Disclosure`s whose one-line
 * summary still states the current values, and the weights' validity, so a
 * save refused for an off-sum weight set says why without opening anything.
 * At >= 1280 px the simulator is a sticky right column: try the policy
 * against a run while editing it, without scrolling to the bottom and back.
 *
 * W27b PAN-05: Publish and Deactivate ask in the page (`InlineConfirm`), not
 * with the browser's prompt: Publish right under the page header, Deactivate
 * right under its policy card. The strip's own button is the only sender.
 * D-140: "New version from this" asks the same way (it creates a draft), and
 * D-141: a never-published draft's Delete asks under its card.
 *
 * D-141: the list shows the active policies and the drafts first; versions
 * that were published and later replaced or deactivated sit under a closed
 * "Past versions" section (they are kept: past verdicts name them). With no
 * active policy the list says the built-in rule applies.
 */
import { Fragment, useState } from 'react';
import { useProjectStore } from '@/store/projectStore';
import { useNavigate, useParams } from 'react-router-dom';
import toast from 'react-hot-toast';
import { clsx } from 'clsx';
import { ArrowLeft, Plus } from 'lucide-react';
import PageHeader from '@/components/ui/PageHeader';
import { PANEL_TITLE_CLASS } from '@/components/ui/PanelHeader';
import DataUnavailable from '@/components/ui/DataUnavailable';
import Disclosure from '@/components/ui/Disclosure';
import InlineConfirm from '@/components/ui/inPage/InlineConfirm';
import { helpTopicParam } from '@/components/help/helpTopics';
import {
  type PolicyDocument,
  type PolicyKindBudget,
  type PolicyRule,
  type RuleEvaluation,
  type SimulateResponse,
  DEFAULT_THRESHOLDS,
  DEFAULT_WEIGHTS,
  DEFAULT_PASS_RATE_BANDS,
  DEFAULT_HARD_CAPS,
  DEFAULT_KIND_RULES,
  type PolicySummary,
  createPolicy,
  deactivatePolicy,
  deletePolicy,
  publishPolicy,
  simulatePolicy,
  updatePolicy,
} from '../services/policyService';
import { usePolicies, usePolicy } from '@/hooks/usePolicyEditor';
import RunPicker from '@/components/runs/RunPicker';
import PolicyVersions from '@/components/policies/PolicyVersions';
import DecisionChip from '@/components/ui/DecisionChip';
import {
  POLICY_FIELD_LABELS, RULE_TYPE_LABEL, fieldLabel, policyWordsIn, ruleActionOption, ruleTypeLabel,
} from '@/content/labels';
import { usePermissions } from '@/hooks/usePermissions';
import { extractErrorMessage } from '@/services/apiErrors';
import { appMutate } from '@/utils/swrCacheMutate';
import { formatDay } from '@/utils/formatters';
import { describeLoadError } from '@/utils/loadError';

/** `usePolicies`' SWR key (`hooks/usePolicyEditor.ts`), revalidated after a refused publish. */
const POLICIES_LIST_KEY = 'release-gate-policies';
/** `usePolicy`'s: the answer to a save or a publish replaces the cached copy, which the editor opens on. */
const POLICY_KEY = 'release-gate-policy';

/**
 * Every write here -- create, save, publish, deactivate, and the simulator --
 * is ADMIN on the API (`routers/release_gate_policies.py`). The page itself is
 * a management route, open to QA leads, who read the policies but were
 * offered every control and got a 403 from each.
 */
const ADMIN_REQUIRED = 'Admin role required';

const RULE_TYPES = [
  { type: 'pr_draft_review', label: RULE_TYPE_LABEL.pr_draft_review, defaultParams: {} },
  { type: 'flaky_recurrence', label: RULE_TYPE_LABEL.flaky_recurrence, defaultParams: { max_flaky_tests: 10, action: 'BLOCK' } },
  { type: 'open_defect_limit', label: RULE_TYPE_LABEL.open_defect_limit, defaultParams: { max_open_defects: 5, action: 'BLOCK' } },
  { type: 'dimension_ceiling', label: RULE_TYPE_LABEL.dimension_ceiling, defaultParams: { dimension: 'regression_likely', max_score: 70, action: 'BLOCK' } },
  { type: 'override_rules', label: RULE_TYPE_LABEL.override_rules, defaultParams: { allow_override_to_go_from_no_go: true, require_reason_min_length: 0 } },
  // EXEC-05 (owner decision D44): the only way a slowdown can block a
  // release. Opt-in: no policy has it until it is added here. It reads the
  // run's duration findings; a run that was not measured never trips it.
  { type: 'perf_regression', label: RULE_TYPE_LABEL.perf_regression, defaultParams: { max_spikes: 0, min_sigma: 3, suite_ratio: 1.5, max_suite_regressions: 0, action: 'BLOCK' } },
];

/** Issue 998: the seven risk dimensions with their full names and one-line meanings, from the one label map. */
const DIMENSIONS = (Object.keys(POLICY_FIELD_LABELS.dimensions) as Array<keyof typeof POLICY_FIELD_LABELS.dimensions>)
  .map((key) => ({ key, ...POLICY_FIELD_LABELS.dimensions[key] }));

/** A failed rule's effect, in words ("Block: the verdict is No-Go"); the stored action stays the option's value. */
const RULE_ACTIONS = ['BLOCK', 'WARN', 'INFO'] as const;

function emptyDocument(): PolicyDocument {
  return {
    schema_version: 1,
    thresholds: { ...DEFAULT_THRESHOLDS },
    dimension_weights: { ...DEFAULT_WEIGHTS },
    rules: [],
    pass_rate_bands: { ...DEFAULT_PASS_RATE_BANDS },
    hard_caps: { ...DEFAULT_HARD_CAPS },
    kind_rules: { ...DEFAULT_KIND_RULES },
  };
}

/** The four thresholds, in the form's order (their labels: `POLICY_FIELD_LABELS`). */
const THRESHOLD_KEYS = ['go_threshold', 'no_go_threshold', 'pass_rate_minimum', 'pass_rate_hard_floor_factor'] as const;

const EXCLUDABLE_KINDS = [
  { key: 'infrastructure', label: 'Infrastructure', hint: 'Environment, network, platform, runner failures' },
  { key: 'test_code', label: 'Test code', hint: 'Broken scripts, bad fixtures, flaky test-side races' },
] as const;

// The app's form look (`.input`, as on the release dialog), a label above
// each field, and a section per card.
const FIELD = 'input mt-1 disabled:opacity-70';
const FIELD_SM = 'input mt-0.5 px-2 py-1 text-xs disabled:opacity-70';
const LABEL = 'text-xs text-[var(--color-text-muted)]';
const LABEL_SM = 'text-2xs text-[var(--color-text-muted)]';
const HINT = 'text-2xs text-[var(--color-text-muted)] mt-0.5';
const SECTION = 'card space-y-3';
// W40 F-1: each card's h2 is the panel title role (`PANEL_TITLE_CLASS`, was a local 13 px copy). Its `m-0` beats
// SECTION's `space-y-3` (a zero-specificity margin), so an h2 that is the card's direct child adds `mb-3`.

/**
 * D-139: a failed request's toast carries the server's sentence ("No release
 * decision found for this run…"), never Axios's "Request failed with status
 * code 404". A 404 is not toasted globally, so this toast is the only one.
 */
const serverError = (err: unknown, fallback: string): string => {
  const detail = (err as { response?: { data?: { detail?: unknown } } } | null)?.response?.data?.detail;
  return extractErrorMessage(detail, fallback);
};

/**
 * "What would this policy have said about run X?" — the document as edited
 * (saved or not) against a past run, beside the form at >= 1280 px.
 *
 * W11 GATE-02: the run is PICKED (`RunPicker`, its search and its "Paste run
 * ID" field), from the POLICY's project's runs; the system default searches
 * the top bar's scope (every visible run in All Projects). The server rule is
 * unchanged: an admin may simulate any run they can read.
 */
function PolicySimulator({
  doc, canSimulate, projectId,
}: { doc: PolicyDocument; canSimulate: boolean; projectId: string | null }) {
  const [simRunId, setSimRunId] = useState('');
  const [simResult, setSimResult] = useState<SimulateResponse | null>(null);
  const [simulating, setSimulating] = useState(false);

  const handleSimulate = async () => {
    if (!simRunId.trim()) { toast.error('Choose a run to simulate'); return; }
    setSimulating(true);
    try {
      const result = await simulatePolicy(simRunId.trim(), doc);
      setSimResult(result);
    } catch (err) {
      toast.error(serverError(err, 'Simulation failed'));
    } finally {
      setSimulating(false);
    }
  };

  return (
    <section
      data-policy-simulator=""
      aria-labelledby="policy-simulator-title"
      className={clsx(SECTION, 'xl:sticky xl:top-4')}
    >
      <h2 id="policy-simulator-title" className={`${PANEL_TITLE_CLASS} mb-3`}>Policy Simulator</h2>
      <p className="text-xs text-[var(--color-text-muted)]">Test this policy against a past run to see how the decision would change.</p>
      <div>
        <div className="flex items-end gap-2">
          <div className="min-w-0 flex-1">
            {/* `align="right"`: at >= 1280 px the simulator is the 360 px right
                column, and a left-aligned 420 px popover would run past the
                page's right edge; right-aligned it opens over the form. */}
            <RunPicker
              label="Past run"
              value={simRunId}
              onChange={setSimRunId}
              testId="policy-sim-run"
              projectId={projectId}
              align="right"
            />
          </div>
          <button onClick={handleSimulate} disabled={simulating || !canSimulate}
            title={canSimulate ? undefined : ADMIN_REQUIRED}
            className="shrink-0 px-4 py-2 bg-[var(--status-flaky-bg)] text-[var(--color-text)] rounded-lg hover:bg-[var(--status-flaky-bg)] text-sm disabled:opacity-50">
            {simulating ? 'Simulating...' : 'Simulate'}
          </button>
        </div>
      </div>

      {simResult && (
        <div data-policy-simulation="" className="bg-[var(--color-bg)]/50 rounded-lg p-3 space-y-3">
          <div className="grid grid-cols-2 gap-3 text-center">
            <div>
              <p className="text-xs text-[var(--color-text-muted)]">Original</p>
              {/* Issue 998 / 992: the one verdict chip (Go / Conditional / No-Go), never the stored value; the
                  number is the risk score, where lower is better. */}
              <p className="my-1"><DecisionChip decision={simResult.original_recommendation} className="text-sm" /></p>
              <p className="text-xs text-[var(--color-text-muted)]">Risk score {simResult.original_composite.toFixed(1)} (lower is better)</p>
            </div>
            <div>
              <p className="text-xs text-[var(--color-text-muted)]">Simulated</p>
              <p className="my-1"><DecisionChip decision={simResult.simulated_recommendation} className="text-sm" /></p>
              <p className="text-xs text-[var(--color-text-muted)]">Risk score {simResult.simulated_composite.toFixed(1)} (lower is better)</p>
            </div>
          </div>
          {/* The server's sentence, its stored words made readable ("NO_GO" → "No-Go"). */}
          <p className="text-sm text-[var(--color-text-secondary)]">{policyWordsIn(simResult.diff_summary)}</p>
          {simResult.rule_evaluations.length > 0 && (
            <div className="space-y-1">
              {simResult.rule_evaluations.map((ev: RuleEvaluation) => (
                <div key={ev.rule_id} className="flex items-start gap-2 text-xs">
                  <span aria-hidden="true" className={clsx('mt-1 w-1.5 h-1.5 shrink-0 rounded-full', ev.passed ? 'bg-[var(--ui-success)]' : 'bg-[var(--ui-danger)]')} />
                  <span className="text-[var(--color-text-muted)]">{ev.passed ? 'Passed' : 'Failed'}</span>
                  <span className="text-[var(--color-text-secondary)]">{ev.rule_name}</span>
                  <span className="text-[var(--color-text-muted)]">{policyWordsIn(ev.message)}</span>
                </div>
              ))}
            </div>
          )}
        </div>
      )}
    </section>
  );
}

export default function PolicyEditorPage() {
  const { policyId } = useParams<{ policyId: string }>();
  // One form per policy: "new" and the next policy never start on the last one's values.
  return <PolicyEditor key={policyId ?? 'list'} policyId={policyId} />;
}

function PolicyEditor({ policyId }: { policyId: string | undefined }) {
  const navigate = useNavigate();
  const projects = useProjectStore((state) => state.projects);
  const { isAdmin } = usePermissions();
  /**
   * Name the project a policy governs, not its id.
   *
   * This list used to render `project_id.slice(0, 8)` — three policies for
   * three different projects, told apart only by comparing hex fragments, on
   * the one surface whose job is to say which thresholds apply where. The
   * names are already in the store; `/releases` renders the same relationship
   * correctly, so this was an inconsistency rather than a data limitation.
   *
   * Falls back to the truncated id when the lookup misses, which happens for a
   * policy on a project the signed-in user cannot see — better a short id than
   * a blank or a confident wrong name.
   */
  const projectLabel = (projectId: string): string =>
    projects.find((project) => project.id === projectId)?.name
    ?? `${projectId.slice(0, 8)}...`;
  const isNew = !policyId || policyId === 'new';

  // Editor state
  const [name, setName] = useState('');
  const [description, setDescription] = useState('');
  const [projectId, setProjectId] = useState<string | null>(null);
  const [doc, setDoc] = useState<PolicyDocument>(emptyDocument());
  const [isDraft, setIsDraft] = useState(true);
  // A draft is editable by an ADMIN only (every write route is ADMIN).
  const editable = isDraft && isAdmin;
  const [saving, setSaving] = useState(false);
  // The two questions asked in the page: Publish (the editor) and Deactivate
  // (one policy card of the list at a time).
  const [confirmingPublish, setConfirmingPublish] = useState(false);
  const [confirmingDeactivate, setConfirmingDeactivate] = useState<string | null>(null);
  // D-141: the draft whose Delete is being asked about (one card at a time,
  // shared with Deactivate's question so only one strip is open).
  const [confirmingDelete, setConfirmingDelete] = useState<string | null>(null);
  // D-140: "New version from this" creates a draft, so it asks first.
  const [confirmingBranch, setConfirmingBranch] = useState(false);
  // The stored policy the editable form fields below were seeded from, for the
  // "adjust state during render" seeding (below) instead of a
  // set-state-in-effect.
  const [seededPolicy, setSeededPolicy] = useState<PolicySummary | null>(null);

  // Data fetches are SWR hooks — each owns its loading/data/error state and
  // re-keys on the route params, so the page no longer drives state from a
  // load-on-mount effect. List mode fetches the policy list (and exposes
  // `refreshPolicies` so a deactivate can revalidate it); edit mode fetches the
  // single policy keyed on its id.
  const listMode = isNew && !policyId;
  const {
    policies,
    isLoading: policiesLoading,
    isError: policiesError,
    error: policiesFailure,
    mutate: refreshPolicies,
  } = usePolicies(listMode);
  const {
    policy: loadedPolicy,
    isLoading: policyLoading,
    error: policyError,
    mutate: reloadPolicy,
  } = usePolicy(policyId, !isNew);

  // Seed the editable form fields from the loaded policy during render (the
  // "adjust state during render" pattern), tracked by `seededPolicy`, instead
  // of from a set-state-in-effect. React re-renders synchronously with the new
  // state before painting, so the form shows the loaded values without a flash.
  // It opens on a cached copy, so it follows the answer that comes after it
  // until a field is changed; a published policy has no edits to keep.
  const edited = seededPolicy !== null
    && (name !== seededPolicy.name || description !== (seededPolicy.description || '') || doc !== seededPolicy.rules);
  if (loadedPolicy && loadedPolicy !== seededPolicy && !(edited && loadedPolicy.is_draft)) {
    setSeededPolicy(loadedPolicy);
    setName(loadedPolicy.name);
    setDescription(loadedPolicy.description || '');
    setProjectId(loadedPolicy.project_id);
    setDoc(loadedPolicy.rules as PolicyDocument);
    setIsDraft(loadedPolicy.is_draft);
  }

  // Surface load failures the way the old single-shot try/catch did.
  const loading = listMode ? policiesLoading : policyLoading;
  const displayError =
    (listMode && policiesError && 'Could not load policies') ||
    (!isNew && policyError && describeLoadError(policyError).message) ||
    null;

  const weightsSum = Object.values(doc.dimension_weights).reduce((s, v) => s + v, 0);
  const weightsValid = Math.abs(weightsSum - 1.0) <= 0.01;

  const handleSave = async () => {
    if (!name.trim()) { toast.error('Name is required'); return; }
    if (!weightsValid) { toast.error('Dimension weights must sum to 1.0'); return; }
    if (doc.thresholds.go_threshold >= doc.thresholds.no_go_threshold) {
      toast.error(`"${POLICY_FIELD_LABELS.thresholds.go_threshold.label}" must be less than "${POLICY_FIELD_LABELS.thresholds.no_go_threshold.label}"`);
      return;
    }
    const bands = doc.pass_rate_bands ?? DEFAULT_PASS_RATE_BANDS;
    if (!(bands.orange_min < bands.yellow_min && bands.yellow_min < bands.green_min)) {
      toast.error('Each pass-rate band must start above the one before it (Conditional, then Go, then green)');
      return;
    }
    setSaving(true);
    try {
      if (isNew) {
        const created = await createPolicy({ project_id: projectId, name, description, rules: doc });
        toast.success('Policy created');
        navigate(`/policies/${created.id}`, { replace: true });
      } else if (policyId) {
        const saved = await updatePolicy(policyId, { name, description, rules: doc });
        void appMutate([POLICY_KEY, policyId], saved, { revalidate: false });
        toast.success('Policy saved');
      }
    } catch (err) {
      toast.error(serverError(err, 'Save failed'));
    } finally {
      setSaving(false);
    }
  };

  const handlePublish = async () => {
    if (!policyId) return;
    try {
      const published = await publishPolicy(policyId);
      void appMutate([POLICY_KEY, policyId], published, { revalidate: false });
      toast.success('Policy published and activated');
      setIsDraft(false);
    } catch (err) {
      // GATE-03: the publish request suppresses the interceptor's toast, so
      // this is the only one, and it carries the server's sentence (another
      // admin's publish won the race, or "Policy is already published"), not
      // Axios's "Request failed with status code 409".
      const response = (err as { response?: { status?: number; data?: { detail?: unknown } } }).response;
      toast.error(extractErrorMessage(response?.data?.detail, 'Publish failed'));
      // Reload the list, so the winner's Active badge is what the reader sees
      // next: on a 409 the scope's active policy changed under this draft.
      void appMutate([POLICIES_LIST_KEY]);
      if (response?.status === 409) navigate('/policies');
    }
  };

  /**
   * W11 GATE-02: a new DRAFT from a published version — same scope, same name,
   * this version's `rules` verbatim, its description copied — through the
   * existing create (the server allocates the next version under the scope
   * lock). Then the editor opens the draft.
   */
  const [branching, setBranching] = useState(false);
  const handleNewVersion = async () => {
    if (!loadedPolicy) return;
    setBranching(true);
    try {
      const created = await createPolicy({
        project_id: loadedPolicy.project_id,
        name: loadedPolicy.name,
        description: loadedPolicy.description,
        rules: loadedPolicy.rules,
      });
      toast.success(`Draft v${created.version} created from v${loadedPolicy.version}.`);
      navigate(`/policies/${created.id}`);
    } catch (err) {
      toast.error(serverError(err, 'Could not create the draft'));
    } finally {
      setBranching(false);
    }
  };

  const handleDeactivate = async (id: string) => {
    try {
      await deactivatePolicy(id);
      toast.success('Policy deactivated');
      refreshPolicies();
    } catch (err) {
      toast.error(serverError(err, 'Could not deactivate the policy'));
    }
  };

  /**
   * D-141: delete a never-published draft. A refusal (it was published in the
   * meantime, or a stored decision names it) toasts the server's sentence and
   * re-reads the list, so the reader sees the row's real state.
   */
  const handleDelete = async (id: string) => {
    try {
      await deletePolicy(id);
      toast.success('Draft deleted');
    } catch (err) {
      toast.error(serverError(err, 'Could not delete the draft'));
    }
    refreshPolicies();
  };

  const addRule = (type: string) => {
    const tmpl = RULE_TYPES.find(r => r.type === type);
    if (!tmpl) return;
    const newRule: PolicyRule = {
      id: `${type}-${Date.now()}`,
      name: tmpl.label,
      type,
      enabled: true,
      params: { ...tmpl.defaultParams },
    };
    setDoc(d => ({ ...d, rules: [...d.rules, newRule] }));
  };

  const removeRule = (idx: number) => {
    setDoc(d => ({ ...d, rules: d.rules.filter((_, i) => i !== idx) }));
  };

  const updateRule = (idx: number, updates: Partial<PolicyRule>) => {
    setDoc(d => ({
      ...d,
      rules: d.rules.map((r, i) => i === idx ? { ...r, ...updates } : r),
    }));
  };

  const updateRuleParam = (idx: number, key: string, value: unknown) => {
    setDoc(d => ({
      ...d,
      rules: d.rules.map((r, i) => i === idx ? { ...r, params: { ...r.params, [key]: value } } : r),
    }));
  };

  // ── List mode ─────────────────────────────────────────────────────────────

  if (isNew && !policyId) {
    // D-141: active policies and drafts first; a version that was published
    // and is no longer active is a past version (kept, under a closed section).
    const currentPolicies = [
      ...policies.filter(p => p.is_active),
      ...policies.filter(p => !p.is_active && p.is_draft),
    ];
    const pastPolicies = policies.filter(p => !p.is_active && !p.is_draft);
    // Only on a list that loaded: a failed read is not "nothing is active".
    const noneActive = !loading && !policiesError && !policies.some(p => p.is_active);

    const renderRow = (p: PolicySummary) => (
      <Fragment key={p.id}>
        <div className="card flex justify-between items-center">
          <div>
            <div className="flex items-center gap-2">
              <span className="text-[var(--color-text)] font-medium">{p.name}</span>
              <span className="text-[var(--color-text-muted)] text-xs">v{p.version}</span>
              <span className={clsx('px-2 py-0.5 rounded text-xs', {
                'bg-[var(--status-passed-bg)]/40 text-[var(--status-passed-ink)]': p.is_active,
                'bg-[var(--status-skipped-bg)]/40 text-[var(--status-skipped-ink)]': p.is_draft && !p.is_active,
                'bg-[var(--color-bg-secondary)] text-[var(--color-text-muted)]': !p.is_draft && !p.is_active,
              })}>
                {p.is_active ? 'Active' : p.is_draft ? 'Draft' : 'Inactive'}
              </span>
            </div>
            <p className="text-xs text-[var(--color-text-muted)] mt-1">
              {p.project_id ? `Project: ${projectLabel(p.project_id)}` : 'System Default'}
              {' · '}Created: {formatDay(p.created_at)}
            </p>
          </div>
          <div className="flex gap-2">
            <button onClick={() => navigate(`/policies/${p.id}`)} className="px-3 py-1 text-xs bg-[var(--color-bg-secondary)] rounded hover:bg-[var(--color-bg-hover)] text-[var(--color-text-secondary)]">
              {p.is_draft && isAdmin ? 'Edit' : 'View'}
            </button>
            {p.is_active && isAdmin && (
              <button onClick={() => { setConfirmingDelete(null); setConfirmingDeactivate(p.id); }} className="px-3 py-1 text-xs bg-[var(--status-failed-bg)]/50 rounded hover:bg-[var(--status-failed-bg)] text-[var(--status-failed-ink)]">
                Deactivate
              </button>
            )}
            {p.is_draft && !p.is_active && isAdmin && (
              <button onClick={() => { setConfirmingDeactivate(null); setConfirmingDelete(p.id); }} className="px-3 py-1 text-xs bg-[var(--ui-danger-bg)]/40 rounded hover:bg-[var(--ui-danger-bg)] text-[var(--ui-danger-ink)]">
                Delete
              </button>
            )}
          </div>
        </div>
        {confirmingDeactivate === p.id && p.is_active && isAdmin && (
          <div data-in-page-row="">
            <InlineConfirm
              message="Deactivate this policy?"
              confirmLabel="Deactivate"
              tone="danger"
              onConfirm={() => { setConfirmingDeactivate(null); void handleDeactivate(p.id); }}
              onCancel={() => setConfirmingDeactivate(null)}
            />
          </div>
        )}
        {confirmingDelete === p.id && p.is_draft && !p.is_active && isAdmin && (
          <div data-in-page-row="">
            <InlineConfirm
              message="Delete this draft? It was never published, so no verdict used it. This cannot be undone."
              confirmLabel="Delete"
              tone="danger"
              onConfirm={() => { setConfirmingDelete(null); void handleDelete(p.id); }}
              onCancel={() => setConfirmingDelete(null)}
            />
          </div>
        )}
      </Fragment>
    );

    return (
      <div className="space-y-4">
        <PageHeader
          compact
          title="Gate policies"
          subtitle="Define per-project release gate thresholds, rules, and override constraints."
          helpTopic={helpTopicParam('/policies')}
          actions={
            <button
              onClick={() => navigate('/policies/new')}
              disabled={!isAdmin}
              title={isAdmin ? undefined : ADMIN_REQUIRED}
              className="btn-primary inline-flex items-center gap-1.5"
            >
              <Plus className="h-4 w-4" /> New Policy
            </button>
          }
        />

        {displayError && <div className="bg-[var(--status-failed-bg)]/30 border border-[var(--status-failed-bd)] rounded-lg p-3 text-[var(--status-failed-ink)] text-sm">{displayError}</div>}

        {noneActive && (
          <p data-policy-no-active="" className="text-sm text-[var(--color-text-secondary)]">
            No active policy: the built-in rule applies.
          </p>
        )}

        {loading ? (
          <div className="text-[var(--color-text-muted)] text-center py-8">Loading…</div>
        ) : policies.length === 0 && policiesError ? (
          <DataUnavailable error={policiesFailure} onRetry={() => refreshPolicies()} />
        ) : policies.length === 0 ? (
          <div className="text-center py-12 text-[var(--color-text-muted)]">
            No policies configured. Create one to customize release gate thresholds per project.
          </div>
        ) : (
          <>
            {currentPolicies.length > 0 && (
              <div data-primary="" className="space-y-2">
                {currentPolicies.map(renderRow)}
              </div>
            )}
            {/* Kept, not deletable: past verdicts name these versions. Closed
                on load; the active policy and the drafts are what a reader
                comes here for. */}
            {pastPolicies.length > 0 && (
              <div data-policy-past-versions="">
                <Disclosure
                  title="Past versions"
                  summary={`${pastPolicies.length} ${pastPolicies.length === 1 ? 'version' : 'versions'}`}
                >
                  <div className="space-y-2">
                    {pastPolicies.map(renderRow)}
                  </div>
                </Disclosure>
              </div>
            )}
          </>
        )}
      </div>
    );
  }

  // ── Editor mode ───────────────────────────────────────────────────────────

  if (loading) return <div className="text-[var(--color-text-muted)] text-center py-8">Loading…</div>;
  // No form without the stored policy: its built-in defaults could be saved over it.
  if (!isNew && policyError && !loadedPolicy) {
    return (
      <div className="space-y-4">
        <PageHeader
          compact
          title="Gate policy"
          helpTopic={helpTopicParam('/policies')}
          overflow={[{ label: 'Back to policies', href: '/policies', icon: <ArrowLeft className="h-4 w-4" /> }]}
        />
        <DataUnavailable error={policyError} onRetry={() => reloadPolicy()} />
      </div>
    );
  }

  const bands = doc.pass_rate_bands ?? DEFAULT_PASS_RATE_BANDS;
  const bandsValid = bands.orange_min < bands.yellow_min && bands.yellow_min < bands.green_min;
  const caps = doc.hard_caps ?? DEFAULT_HARD_CAPS;
  const kindRules = doc.kind_rules ?? DEFAULT_KIND_RULES;
  const kindBudgets = EXCLUDABLE_KINDS.filter(({ key }) => kindRules[key] != null).map(({ label }) => label.toLowerCase());
  const scope = projectId ? `Project: ${projectLabel(projectId)}` : 'System default';
  const state = isNew ? 'New draft' : isDraft ? 'Draft' : 'Published (read-only)';
  const version = loadedPolicy && !isNew ? ` · v${loadedPolicy.version}` : '';
  // W11 GATE-02: an ADMIN starts the next version from a published one.
  const canBranch = isAdmin && !isNew && !isDraft && loadedPolicy !== null && loadedPolicy !== undefined;

  return (
    <div className="space-y-4">
      <PageHeader
        compact
        title={isNew ? 'New Policy' : `${editable ? 'Edit' : 'View'}: ${name}`}
        subtitle={`${state}${version} · ${scope}`}
        helpTopic={helpTopicParam('/policies')}
        overflow={[{ label: 'Back to policies', href: '/policies', icon: <ArrowLeft className="h-4 w-4" /> }]}
        actions={editable ? (
          <>
            <button onClick={handleSave} disabled={saving} className="btn-primary">
              {saving ? 'Saving...' : 'Save Draft'}
            </button>
            {!isNew && (
              <button onClick={() => setConfirmingPublish(true)} className="px-4 py-2 bg-[var(--status-passed-bg)] text-[var(--color-text)] rounded-lg hover:bg-[var(--status-passed-bg)] text-sm">
                Publish
              </button>
            )}
          </>
        ) : canBranch ? (
          <button type="button" onClick={() => setConfirmingBranch(true)} disabled={branching} className="btn-secondary">
            {branching ? 'Creating…' : 'New version from this'}
          </button>
        ) : undefined}
      />

      {confirmingPublish && editable && !isNew && (
        <InlineConfirm
          message="Publish this policy? It will become active and the previous version will be deactivated."
          confirmLabel="Publish"
          onConfirm={() => { setConfirmingPublish(false); void handlePublish(); }}
          onCancel={() => setConfirmingPublish(false)}
        />
      )}

      {confirmingBranch && canBranch && loadedPolicy && (
        <InlineConfirm
          message={`Create a draft copy of v${loadedPolicy.version}? It opens in the editor and changes nothing until you publish it.`}
          confirmLabel="Create draft"
          onConfirm={() => { setConfirmingBranch(false); void handleNewVersion(); }}
          onCancel={() => setConfirmingBranch(false)}
        />
      )}

      {displayError && <div className="bg-[var(--status-failed-bg)]/30 border border-[var(--status-failed-bd)] rounded-lg p-3 text-[var(--status-failed-ink)] text-sm">{displayError}</div>}

      {!isAdmin && (
        <p data-policy-read-only="" className="text-xs text-[var(--color-text-muted)]">
          Read-only: an Administrator creates, edits, publishes and simulates release gate policies.
        </p>
      )}

      {/* W11 GATE-02: every version of this scope, closed on load (it reads
          the history only once opened); read-only for every role. */}
      {!isNew && loadedPolicy && (
        <PolicyVersions policy={loadedPolicy} onOpen={(id) => navigate(`/policies/${id}`)} />
      )}

      <div data-policy-layout="" className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_360px] xl:items-start">
        <div data-primary="" data-policy-form="" className="min-w-0 space-y-4">
          {/* Metadata — a label/field grid: name and project side by side, the description full width. */}
          <section className={SECTION}>
            <h2 className={`${PANEL_TITLE_CLASS} mb-3`}>Metadata</h2>
            <div className="grid grid-cols-2 gap-3">
              <div>
                <label htmlFor="policy-name" className={LABEL}>Name</label>
                <input id="policy-name" placeholder="Policy Name *" value={name} onChange={e => setName(e.target.value)}
                  className={FIELD} disabled={!editable} />
              </div>
              <div>
                {/* A project picker: it was a free-text "Project ID" a person
                    had to paste a UUID into (browser E2E pass, 2026-10-08). A
                    policy on a project not in the list keeps its own option. */}
                <label htmlFor="policy-project" className={LABEL}>Project</label>
                <select id="policy-project" value={projectId || ''}
                  onChange={e => setProjectId(e.target.value || null)}
                  className={FIELD} disabled={!editable || !isNew}>
                  <option value="">System default (every project)</option>
                  {projectId && !projects.some(project => project.id === projectId) && (
                    <option value={projectId}>{projectLabel(projectId)}</option>
                  )}
                  {projects.map(project => (
                    <option key={project.id} value={project.id}>{project.name}</option>
                  ))}
                </select>
                <p className={HINT}>
                  {editable && !isNew ? 'Set when the policy was created. For another project, create a new policy.' : scope}
                </p>
              </div>
            </div>
            <div>
              <label htmlFor="policy-description" className={LABEL}>Description</label>
              <textarea id="policy-description" placeholder="Description" value={description} onChange={e => setDescription(e.target.value)}
                className={clsx(FIELD, 'h-16 resize-y')} disabled={!editable} />
            </div>
          </section>

          {/* Thresholds */}
          <section className={SECTION}>
            <h2 className={`${PANEL_TITLE_CLASS} mb-3`}>Thresholds</h2>
            <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
              {/* W11 GATE-02: the labels are the Compare list's too (one table). */}
              {THRESHOLD_KEYS.map((key) => (
                <div key={key}>
                  <label htmlFor={`policy-threshold-${key}`} className={LABEL}>{fieldLabel(POLICY_FIELD_LABELS.thresholds[key])}</label>
                  <input id={`policy-threshold-${key}`} type="number" step="0.1"
                    value={doc.thresholds[key]}
                    onChange={e => setDoc(d => ({ ...d, thresholds: { ...d.thresholds, [key]: parseFloat(e.target.value) || 0 } }))}
                    className={FIELD} disabled={!editable} />
                  <p className={HINT}>{POLICY_FIELD_LABELS.thresholds[key].hint}</p>
                </div>
              ))}
            </div>
          </section>

          {/* Pass-Rate Bands (4-colour build verdict) */}
          <section className={SECTION}>
            <div className="flex justify-between items-center">
              <h2 className={PANEL_TITLE_CLASS}>Pass-Rate Bands</h2>
              <span className={clsx('text-xs', bandsValid ? 'text-[var(--status-passed-ink)]' : 'text-[var(--status-failed-ink)]')}>
                {bandsValid ? 'Bands valid' : 'Each band must start above the one before it (Conditional, then Go, then green)'}
              </span>
            </div>
            <p className="text-2xs text-[var(--color-text-muted)]">
              The verdict by pass rate: Go from &ldquo;{POLICY_FIELD_LABELS.bands.yellow_min.label}&rdquo;, Conditional
              from &ldquo;{POLICY_FIELD_LABELS.bands.orange_min.label}&rdquo;, No-Go under it. A Go shows yellow until
              &ldquo;{POLICY_FIELD_LABELS.bands.green_min.label}&rdquo;. Hard caps can move the verdict down one step at a time.
            </p>
            <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
              {(['orange_min', 'yellow_min', 'green_min'] as const).map((key) => {
                const { hint } = POLICY_FIELD_LABELS.bands[key];
                return (
                <div key={key}>
                  <label htmlFor={`policy-band-${key}`} className={LABEL}>{fieldLabel(POLICY_FIELD_LABELS.bands[key])}</label>
                  <input id={`policy-band-${key}`} type="number" step="0.1" min={0} max={100}
                    value={bands[key]}
                    onChange={e => setDoc(d => ({
                      ...d,
                      pass_rate_bands: {
                        ...(d.pass_rate_bands ?? DEFAULT_PASS_RATE_BANDS),
                        [key]: parseFloat(e.target.value) || 0,
                      },
                    }))}
                    className={FIELD}
                    disabled={!editable} />
                  <p className={HINT}>{hint}</p>
                </div>
                );
              })}
            </div>
          </section>

          {/* Rules */}
          <section className={SECTION}>
            <div className="flex justify-between items-center">
              <h2 className={PANEL_TITLE_CLASS}>Rules</h2>
              {editable && (
                <select aria-label="Add rule" onChange={e => { if (e.target.value) { addRule(e.target.value); e.target.value = ''; } }}
                  className="input w-auto px-3 py-1.5 text-xs" defaultValue="">
                  <option value="" disabled>+ Add Rule</option>
                  {RULE_TYPES.filter(t => projectId || t.type !== 'pr_draft_review').map(t => <option key={t.type} value={t.type}>{t.label}</option>)}
                </select>
              )}
            </div>

            {doc.rules.length === 0 && <p className="text-[var(--color-text-muted)] text-sm">No rules configured. The policy will use thresholds only.</p>}

            {doc.rules.map((rule, idx) => (
              <div key={rule.id} data-policy-rule={rule.type} className="bg-[var(--color-bg-secondary)] rounded-lg p-3 space-y-2">
                <div className="flex justify-between items-center">
                  <div className="flex items-center gap-2">
                    <input type="checkbox" aria-label={`${rule.name} enabled`} checked={rule.enabled}
                      onChange={e => updateRule(idx, { enabled: e.target.checked })} disabled={!editable} />
                    <input aria-label="Rule name" value={rule.name} onChange={e => updateRule(idx, { name: e.target.value })}
                      className="bg-transparent text-[var(--color-text)] text-sm font-medium border-none outline-none" disabled={!editable} />
                    <span className="text-xs text-[var(--color-text-muted)]" title={rule.type}>{ruleTypeLabel(rule.type)}</span>
                  </div>
                  {editable && (
                    <button onClick={() => removeRule(idx)} className="text-xs text-[var(--status-failed-ink)] hover:text-[var(--status-failed-ink)]">Remove</button>
                  )}
                </div>
                <div className="grid grid-cols-3 gap-2">
                  {rule.type === 'pr_draft_review' && (
                    <p className="text-xs text-[var(--color-text-muted)]">
                      Applies when this project evaluates a release. Unreviewed drafts, unapproved cases,
                      failures and unresolved possible bugs block release. Missing evidence prevents a Go.
                      Run simulations do not evaluate this rule.
                    </p>
                  )}
                  {rule.type === 'flaky_recurrence' && (
                    <>
                      <div>
                        <label htmlFor={`policy-rule-${idx}-max-flaky`} className={LABEL_SM}>Most flaky tests</label>
                        <input id={`policy-rule-${idx}-max-flaky`} type="number" value={rule.params.max_flaky_tests as number ?? 10}
                          onChange={e => updateRuleParam(idx, 'max_flaky_tests', parseInt(e.target.value) || 0)}
                          className={FIELD_SM} disabled={!editable} />
                      </div>
                      <div>
                        <label htmlFor={`policy-rule-${idx}-action`} className={LABEL_SM}>When it fails</label>
                        <select id={`policy-rule-${idx}-action`} value={rule.params.action as string ?? 'BLOCK'}
                          onChange={e => updateRuleParam(idx, 'action', e.target.value)}
                          className={FIELD_SM} disabled={!editable}>
                          {RULE_ACTIONS.map((action) => <option key={action} value={action}>{ruleActionOption(action)}</option>)}
                        </select>
                      </div>
                    </>
                  )}
                  {rule.type === 'open_defect_limit' && (
                    <>
                      <div>
                        <label htmlFor={`policy-rule-${idx}-max-defects`} className={LABEL_SM}>Most open defects</label>
                        <input id={`policy-rule-${idx}-max-defects`} type="number" value={rule.params.max_open_defects as number ?? 5}
                          onChange={e => updateRuleParam(idx, 'max_open_defects', parseInt(e.target.value) || 0)}
                          className={FIELD_SM} disabled={!editable} />
                      </div>
                      <div>
                        <label htmlFor={`policy-rule-${idx}-action`} className={LABEL_SM}>When it fails</label>
                        <select id={`policy-rule-${idx}-action`} value={rule.params.action as string ?? 'BLOCK'}
                          onChange={e => updateRuleParam(idx, 'action', e.target.value)}
                          className={FIELD_SM} disabled={!editable}>
                          {RULE_ACTIONS.map((action) => <option key={action} value={action}>{ruleActionOption(action)}</option>)}
                        </select>
                      </div>
                    </>
                  )}
                  {rule.type === 'dimension_ceiling' && (
                    <>
                      <div>
                        <label htmlFor={`policy-rule-${idx}-dimension`} className={LABEL_SM}>Dimension</label>
                        <select id={`policy-rule-${idx}-dimension`} value={rule.params.dimension as string ?? ''}
                          onChange={e => updateRuleParam(idx, 'dimension', e.target.value)}
                          className={FIELD_SM} disabled={!editable}>
                          {!rule.params.dimension && <option value="">None (never blocks)</option>}
                          {DIMENSIONS.map(d => <option key={d.key} value={d.key} title={d.hint}>{d.label}</option>)}
                        </select>
                      </div>
                      <div>
                        <label htmlFor={`policy-rule-${idx}-max-score`} className={LABEL_SM}>Highest score (0-100)</label>
                        <input id={`policy-rule-${idx}-max-score`} type="number" value={rule.params.max_score as number ?? 100}
                          onChange={e => updateRuleParam(idx, 'max_score', parseFloat(e.target.value) || 0)}
                          className={FIELD_SM} disabled={!editable} />
                      </div>
                      <div>
                        <label htmlFor={`policy-rule-${idx}-action`} className={LABEL_SM}>When it fails</label>
                        <select id={`policy-rule-${idx}-action`} value={rule.params.action as string ?? 'BLOCK'}
                          onChange={e => updateRuleParam(idx, 'action', e.target.value)}
                          className={FIELD_SM} disabled={!editable}>
                          {RULE_ACTIONS.slice(0, 2).map((action) => <option key={action} value={action}>{ruleActionOption(action)}</option>)}
                        </select>
                      </div>
                    </>
                  )}
                  {rule.type === 'override_rules' && (
                    <>
                      <div className="flex items-center gap-2">
                        <input id={`policy-rule-${idx}-allow-override`} type="checkbox" checked={rule.params.allow_override_to_go_from_no_go as boolean ?? true}
                          onChange={e => updateRuleParam(idx, 'allow_override_to_go_from_no_go', e.target.checked)} disabled={!editable} />
                        <label htmlFor={`policy-rule-${idx}-allow-override`} className={LABEL_SM}>A No-Go may be overridden to Go</label>
                      </div>
                      <div>
                        <label htmlFor={`policy-rule-${idx}-min-reason`} className={LABEL_SM}>Shortest override reason (characters)</label>
                        <input id={`policy-rule-${idx}-min-reason`} type="number" value={rule.params.require_reason_min_length as number ?? 0}
                          onChange={e => updateRuleParam(idx, 'require_reason_min_length', parseInt(e.target.value) || 0)}
                          className={FIELD_SM} disabled={!editable} />
                      </div>
                    </>
                  )}
                  {rule.type === 'perf_regression' && (
                    <>
                      <div>
                        <label htmlFor={`policy-rule-${idx}-max-spikes`} className={LABEL_SM}>Max slower tests</label>
                        <input id={`policy-rule-${idx}-max-spikes`} type="number" min={0} value={rule.params.max_spikes as number ?? 0}
                          onChange={e => updateRuleParam(idx, 'max_spikes', parseInt(e.target.value) || 0)}
                          className={FIELD_SM} disabled={!editable} />
                      </div>
                      <div>
                        <label htmlFor={`policy-rule-${idx}-min-sigma`} className={LABEL_SM}>Min σ above baseline</label>
                        <input id={`policy-rule-${idx}-min-sigma`} type="number" min={3} step={0.5} value={rule.params.min_sigma as number ?? 3}
                          onChange={e => updateRuleParam(idx, 'min_sigma', parseFloat(e.target.value) || 3)}
                          className={FIELD_SM} disabled={!editable} />
                      </div>
                      <div>
                        <label htmlFor={`policy-rule-${idx}-action`} className={LABEL_SM}>When it fails</label>
                        <select id={`policy-rule-${idx}-action`} value={rule.params.action as string ?? 'BLOCK'}
                          onChange={e => updateRuleParam(idx, 'action', e.target.value)}
                          className={FIELD_SM} disabled={!editable}>
                          {RULE_ACTIONS.map((action) => <option key={action} value={action}>{ruleActionOption(action)}</option>)}
                        </select>
                      </div>
                      <div>
                        <label htmlFor={`policy-rule-${idx}-max-suites`} className={LABEL_SM}>Max slower suites</label>
                        <input id={`policy-rule-${idx}-max-suites`} type="number" min={0} value={rule.params.max_suite_regressions as number ?? 0}
                          onChange={e => updateRuleParam(idx, 'max_suite_regressions', parseInt(e.target.value) || 0)}
                          className={FIELD_SM} disabled={!editable} />
                      </div>
                      <div>
                        <label htmlFor={`policy-rule-${idx}-suite-ratio`} className={LABEL_SM}>Suite slower by (×)</label>
                        <input id={`policy-rule-${idx}-suite-ratio`} type="number" min={1.5} step={0.1} value={rule.params.suite_ratio as number ?? 1.5}
                          onChange={e => updateRuleParam(idx, 'suite_ratio', parseFloat(e.target.value) || 1.5)}
                          className={FIELD_SM} disabled={!editable} />
                      </div>
                      <p className={clsx(HINT, 'col-span-3')}>
                        A test counts when it is at least this many σ above its baseline (10+ runs); a suite when the median of its
                        last 5 runs is this many times the 20 before. A run whose durations were not measured passes.
                      </p>
                    </>
                  )}
                </div>
              </div>
            ))}
          </section>

          {/* Advanced: the tuning behind the rules above, collapsed. Each
              summary states the current values so a closed section still
              reads true, and the weights' sum (a save-time check) says when
              it is off. */}
          <Disclosure
            title="Hard caps"
            summary={`P0 defects ≤ ${caps.max_p0_defects} · flaky ≤ ${caps.max_flaky_count} · new failures (24h) ≤ ${caps.max_new_failures_24h}`}
          >
            <div className="space-y-3">
              <p className="text-2xs text-[var(--color-text-muted)]">
                Exceeding any cap forces No-Go, whatever the pass rate. Set the flaky or new-failure cap to 0 to
                turn it off; 0 for P0 defects means none allowed. A run&apos;s release gate applies the P0 cap and the
                pass-rate bands; the flaky and new-failure caps apply to the project readiness verdict on Home.
              </p>
              <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
                {(['max_p0_defects', 'max_flaky_count', 'max_new_failures_24h'] as const).map((key) => {
                  const { label, hint } = POLICY_FIELD_LABELS.caps[key];
                  return (
                  <div key={key}>
                    <label htmlFor={`policy-cap-${key}`} className={LABEL}>{label}</label>
                    <input id={`policy-cap-${key}`} type="number" step="1" min={0}
                      value={caps[key]}
                      onChange={e => setDoc(d => ({
                        ...d,
                        hard_caps: {
                          ...(d.hard_caps ?? DEFAULT_HARD_CAPS),
                          [key]: parseInt(e.target.value, 10) || 0,
                        },
                      }))}
                      className={FIELD}
                      disabled={!editable} />
                    <p className={HINT}>{hint}</p>
                  </div>
                  );
                })}
              </div>
            </div>
          </Disclosure>

          {/* Failure-Kind Weighting (opt-in, US-9.3) */}
          <Disclosure
            title="Failure-kind weighting"
            summary={kindRules.enabled
              ? `On${kindBudgets.length > 0 ? ` · budgets: ${kindBudgets.join(', ')}` : ' · no budgets'}`
              : 'Off (opt-in)'}
          >
            <div className="space-y-3">
              <label className="flex items-center gap-2 text-xs text-[var(--color-text-muted)]">
                <input
                  type="checkbox"
                  checked={kindRules.enabled ?? false}
                  onChange={e => setDoc(d => ({
                    ...d,
                    kind_rules: { ...(d.kind_rules ?? DEFAULT_KIND_RULES), enabled: e.target.checked },
                  }))}
                  disabled={!editable}
                />
                Enabled (opt-in)
              </label>
              <p className="text-2xs text-[var(--color-text-muted)]">
                Weight failure kinds differently in the gate verdict. Failure kinds come from the analysis
                (derived from the failure-category classifier) — not ground truth. Infrastructure or
test-code failures within their budget do not count towards a No-Go but are always
                reported; exceeding a budget restores full counting. Product failures always count, and
                unknown-kind failures count as product. A No-Go can become at most
                Conditional, never Go. Disabled means verdicts are computed exactly as before.
              </p>
              {(kindRules.enabled ?? false) && (
                <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                  {EXCLUDABLE_KINDS.map(({ key, label, hint }) => {
                    const budget = kindRules[key] ?? null;
                    const setBudget = (next: PolicyKindBudget | null) => setDoc(d => ({
                      ...d,
                      kind_rules: { ...(d.kind_rules ?? DEFAULT_KIND_RULES), enabled: true, [key]: next },
                    }));
                    return (
                      <div key={key} className="bg-[var(--color-bg-secondary)] rounded-lg p-3 space-y-2">
                        <div className="flex items-center gap-2">
                          <input
                            type="checkbox"
                            aria-label={`${label} budget`}
                            checked={budget != null}
                            onChange={e => setBudget(e.target.checked ? { max_failures: 5, downgrade_to: 'CONDITIONAL_GO' } : null)}
                            disabled={!editable}
                          />
                          <span className="text-sm text-[var(--color-text)] font-medium">{label} budget</span>
                        </div>
                        <p className="text-2xs text-[var(--color-text-muted)]">{hint}. No budget = failures of this kind count in full.</p>
                        {budget != null && (
                          <div className="grid grid-cols-2 gap-2">
                            <div>
                              <label htmlFor={`kind-max-${key}`} className={LABEL_SM}>Max failures excused</label>
                              <input id={`kind-max-${key}`} type="number" step="1" min={0} value={budget.max_failures}
                                onChange={e => setBudget({ ...budget, max_failures: Math.max(0, parseInt(e.target.value, 10) || 0) })}
                                className={FIELD_SM} disabled={!editable} />
                            </div>
                            <div>
                              <label htmlFor={`kind-downgrade-${key}`} className={LABEL_SM}>No-Go becomes</label>
                              <select id={`kind-downgrade-${key}`} value={budget.downgrade_to}
                                onChange={() => setBudget({ ...budget, downgrade_to: 'CONDITIONAL_GO' })}
                                className={FIELD_SM} disabled={!editable}>
                                <option value="CONDITIONAL_GO">Conditional</option>
                              </select>
                              <p className={HINT}>Never Go: a fixed rule.</p>
                            </div>
                            <div className="col-span-2">
                              <label className={LABEL_SM} htmlFor={`kind-floor-${key}`}>
                                Min confidence to excuse (optional, 0-100)
                              </label>
                              <input
                                id={`kind-floor-${key}`}
                                type="number" step="1" min={0} max={100}
                                placeholder="No floor"
                                value={budget.min_confidence_to_excuse ?? ''}
                                onChange={e => {
                                  const raw = e.target.value.trim();
                                  setBudget({
                                    ...budget,
                                    min_confidence_to_excuse: raw === ''
                                      ? null
                                      : Math.max(0, Math.min(100, parseInt(raw, 10) || 0)),
                                  });
                                }}
                                className={FIELD_SM} disabled={!editable} />
                              <p className={HINT}>
                                Only failures whose kind confidence meets the floor are excusable;
                                below-floor failures count as product. Empty = no floor (behavior unchanged).
                              </p>
                            </div>
                          </div>
                        )}
                      </div>
                    );
                  })}
                </div>
              )}
            </div>
          </Disclosure>

          {/* TM-5 X8: a release's test plan runs, advisory unless this is on. */}
          <Disclosure title="Test plan runs" summary={doc.manual_runs?.blocking ? 'Block the release' : 'For information'}>
            <div className="space-y-3">
              <label className="flex items-center gap-2 text-xs text-[var(--color-text-muted)]">
                <input
                  type="checkbox"
                  checked={doc.manual_runs?.blocking ?? false}
                  onChange={e => setDoc(d => ({ ...d, manual_runs: { blocking: e.target.checked } }))}
                  disabled={!editable}
                />
                Test plan runs block the release
              </label>
              <p className="text-2xs text-[var(--color-text-muted)]">
                A release&apos;s gate lists its newest test plan run for each plan and environment. With this on, a failed or
                blocked test case in a closed run makes the verdict No-Go, and a run that is still open or has test cases
                without a result leaves the release not evaluated. A release without a test plan run is judged as before.
                It applies in projects with test plan runs turned on.
              </p>
            </div>
          </Disclosure>

          {/* Dimension Weights */}
          <Disclosure
            title="Dimension weights"
            summary={
              <span data-weights-sum="" className={weightsValid ? undefined : 'text-[var(--status-failed-ink)]'}>
                Sum: {weightsSum.toFixed(2)}{weightsValid ? '' : ' (must be 1.00)'}
              </span>
            }
          >
            <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
              {DIMENSIONS.map(({ key, label, hint }) => (
                <div key={key}>
                  <label htmlFor={`policy-weight-${key}`} className={LABEL}>{label}</label>
                  <input id={`policy-weight-${key}`} type="number" step="0.01" min="0" max="1"
                    value={doc.dimension_weights[key as keyof typeof doc.dimension_weights]}
                    onChange={e => setDoc(d => ({
                      ...d, dimension_weights: { ...d.dimension_weights, [key]: parseFloat(e.target.value) || 0 },
                    }))}
                    className={FIELD} disabled={!editable} />
                  <p className={HINT}>{hint}</p>
                </div>
              ))}
            </div>
          </Disclosure>
        </div>

        <PolicySimulator doc={doc} canSimulate={isAdmin} projectId={projectId} />
      </div>
    </div>
  );
}
