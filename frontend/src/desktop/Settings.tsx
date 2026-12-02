// The desktop grader's Settings screen (DESKTOP_PLAN.md section 4, step 0): model providers,
// their keys (kept in Windows Credential Manager, never shown again), the three-stage Test
// connection, and the grading model. The simple path is UCF Orion; other providers and the
// grading options are in the side box.
import { useEffect, useState } from "react";

import { errMsg } from "../grader/util";
import { SideBox, StepLayout } from "../grader/parts";
import {
  deleteKey,
  deleteProvider,
  getSettings,
  groupModels,
  saveGrading,
  saveMessageSettings,
  saveProvider,
  saveReviewSettings,
  testProvider,
  type Grading,
  type Kind,
  type MessageSettings,
  type ProviderView,
  type ReviewSettings,
  type SettingsView,
  type TestResult,
} from "./desktop";

const STAGE_NAMES = { reach: "Reach the address", key: "Key accepted", grade: "One grading call" } as const;

export default function Settings({
  dataFolder,
  onClose,
  onChanged,
}: {
  dataFolder: string;
  onClose: () => void;
  onChanged: (s: SettingsView) => void;
}) {
  const [settings, setSettings] = useState<SettingsView | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [tests, setTests] = useState<Record<string, TestResult | "running">>({});

  const take = (s: SettingsView) => {
    setSettings(s);
    onChanged(s);
  };
  useEffect(() => {
    getSettings().then(setSettings).catch((e) => setError(errMsg(e)));
  }, []);

  const test = async (id: string, model = "") => {
    setTests((t) => ({ ...t, [id]: "running" }));
    try {
      const result = await testProvider(id, model);
      setTests((t) => ({ ...t, [id]: result }));
      take(result.settings);
    } catch (e) {
      setTests((t) => {
        const next = { ...t };
        delete next[id];
        return next;
      });
      setError(errMsg(e));
    }
  };
  const act = async (work: () => Promise<SettingsView>) => {
    setError(null);
    try {
      take(await work());
    } catch (e) {
      setError(errMsg(e));
    }
  };

  if (!settings) return error ? <p className="g-callout">{error}</p> : null;
  const empty = settings.providers.length === 0;

  const side = (
    <>
      <AddProvider settings={settings} onAdded={(s, id) => (take(s), void test(id))} onError={setError} />
      <GradingOptions settings={settings} onSave={(g) => act(() => saveGrading(g))} />
      {!empty && <MessageOptions settings={settings} onSave={(m) => act(() => saveMessageSettings(m))} />}
      <ReviewOptions review={settings.review} onSave={(r) => act(() => saveReviewSettings(r))} />
      <SideBox title="Data folder">
        <p className="g-muted small">
          Problem banks, runs, cached answers and these settings are kept in <code>{dataFolder}</code>. Keys are
          kept in Windows Credential Manager, as "Rubric Grader: …".
        </p>
      </SideBox>
    </>
  );

  return (
    <StepLayout side={side} sideLabel="More settings">
      <section className="g-card">
        <div className="g-row between">
          <h2>Settings</h2>
          {!empty && (
            <button className="g-ghost" onClick={onClose}>
              Back to grading
            </button>
          )}
        </div>
        {error && <p className="g-callout">{error}</p>}
        {empty ? (
          <AddOrion settings={settings} onAdded={(s, id) => (take(s), void test(id))} onError={setError} />
        ) : (
          settings.providers.map((p) => (
            <ProviderCard
              key={p.id}
              provider={p}
              result={tests[p.id]}
              onTest={(model) => test(p.id, model)}
              onSave={(change) =>
                act(() =>
                  saveProvider({ id: p.id, kind: p.kind, name: p.name, address: p.address, api_version: p.api_version, deployments: p.deployments, ...change }),
                )
              }
              onRemoveKey={() => act(() => deleteKey(p.id))}
              onRemove={() => act(() => deleteProvider(p.id))}
            />
          ))
        )}
      </section>
      {!empty && <GradingModel settings={settings} onSave={(g) => act(() => saveGrading(g))} />}
    </StepLayout>
  );
}

function AddOrion({
  settings,
  onAdded,
  onError,
}: {
  settings: SettingsView;
  onAdded: (s: SettingsView, id: string) => void;
  onError: (m: string) => void;
}) {
  const [key, setKey] = useState("");
  const [address, setAddress] = useState(settings.kinds.orion.address);
  const [busy, setBusy] = useState(false);
  const add = async () => {
    setBusy(true);
    try {
      const saved = await saveProvider({ kind: "orion", address, key });
      setKey("");
      onAdded(saved, saved.id);
    } catch (e) {
      onError(errMsg(e));
    } finally {
      setBusy(false);
    }
  };
  return (
    <>
      <p className="g-muted">
        To grade, the grader needs a model provider. Paste your UCF Orion key below. It is kept in Windows
        Credential Manager, and sent only to UCF's gateway. Azure OpenAI and other servers are under "More settings".
      </p>
      <label className="g-field">
        UCF Orion key
        <input type="password" autoComplete="off" spellCheck={false} value={key} onChange={(e) => setKey(e.target.value)} />
      </label>
      <details className="g-details-box">
        <summary>Address</summary>
        <label className="g-field">
          UCF's gateway
          <input value={address} onChange={(e) => setAddress(e.target.value)} spellCheck={false} />
        </label>
      </details>
      <div className="g-row">
        <button className="g-primary" disabled={busy || !key.trim()} onClick={add}>
          {busy ? "Saving…" : "Save and test"}
        </button>
      </div>
    </>
  );
}

function ProviderCard({
  provider,
  result,
  onTest,
  onSave,
  onRemoveKey,
  onRemove,
}: {
  provider: ProviderView;
  result: TestResult | "running" | undefined;
  onTest: (model: string) => void;
  onSave: (change: { key?: string; address?: string; api_version?: string; deployments?: string[] }) => void;
  onRemoveKey: () => void;
  onRemove: () => void;
}) {
  const [key, setKey] = useState("");
  const [replacing, setReplacing] = useState(false);
  const [address, setAddress] = useState(provider.address);
  const [apiVersion, setApiVersion] = useState(provider.api_version);
  const [deployments, setDeployments] = useState(provider.deployments.join("\n"));
  useEffect(() => {
    setAddress(provider.address);
    setApiVersion(provider.api_version);
    setDeployments(provider.deployments.join("\n"));
  }, [provider.address, provider.api_version, provider.deployments]);
  const azure = provider.kind === "azure";
  const typedDeployments = deployments.split(/[\n,]/).map((d) => d.trim()).filter(Boolean);
  const changed =
    address.trim() !== provider.address ||
    (azure && (apiVersion.trim() !== provider.api_version || typedDeployments.join("\n") !== provider.deployments.join("\n")));
  const askKey = provider.needs_key && (!provider.key_saved || replacing);
  return (
    <div className="g-provider">
      <div className="g-row between">
        <h3>{provider.label}</h3>
        <span className="g-muted small">{provider.address}</span>
      </div>
      {provider.warnings.map((w) => (
        <p key={w} className="g-warn">
          {w}
        </p>
      ))}
      {askKey ? (
        <div className="g-row">
          <input
            type="password"
            autoComplete="off"
            spellCheck={false}
            placeholder="Paste the key"
            value={key}
            onChange={(e) => setKey(e.target.value)}
            aria-label={`Key for ${provider.label}`}
          />
          <button
            className="g-primary"
            disabled={!key.trim()}
            onClick={() => {
              onSave({ key });
              setKey("");
              setReplacing(false);
            }}
          >
            Save key
          </button>
          {replacing && (
            <button className="g-ghost" onClick={() => setReplacing(false)}>
              Keep the saved key
            </button>
          )}
        </div>
      ) : (
        <div className="g-row">
          <span className="g-ok">{provider.key_saved ? "Key saved" : "No key needed"}</span>
          {provider.needs_key && (
            <>
              <button className="g-ghost small" onClick={() => setReplacing(true)}>
                Replace
              </button>
              <button className="g-ghost small" onClick={onRemoveKey}>
                Remove key
              </button>
            </>
          )}
        </div>
      )}
      <details className="g-details-box">
        <summary>{azure ? "Endpoint, API version and deployments" : "Address"}</summary>
        <label className="g-field">
          {azure ? "Endpoint" : "Address"}
          <input value={address} spellCheck={false} onChange={(e) => setAddress(e.target.value)} />
        </label>
        {azure && (
          <>
            <label className="g-field">
              API version
              <input value={apiVersion} spellCheck={false} onChange={(e) => setApiVersion(e.target.value)} />
            </label>
            <label className="g-field">
              Deployment names (one per line)
              <textarea rows={2} value={deployments} spellCheck={false} onChange={(e) => setDeployments(e.target.value)} />
            </label>
          </>
        )}
        <button
          className="g-ghost small"
          disabled={!changed || !address.trim()}
          onClick={() => onSave(azure ? { address, api_version: apiVersion, deployments: typedDeployments } : { address })}
        >
          Save changes
        </button>
      </details>
      <div className="g-row">
        <button className="g-primary" disabled={result === "running" || (provider.needs_key && !provider.key_saved)} onClick={() => onTest("")}>
          {result === "running" ? "Testing…" : "Test connection"}
        </button>
        <button className="g-ghost small" onClick={onRemove}>
          Remove this provider
        </button>
      </div>
      {result && result !== "running" && <TestStages result={result} />}
    </div>
  );
}

function TestStages({ result }: { result: TestResult }) {
  return (
    <ul className="g-stages">
      {result.stages.map((s) => (
        <li key={s.name} className={s.ok === true ? "ok" : s.ok === false ? "bad" : "skipped"}>
          <strong>
            {s.ok === true ? "✓" : s.ok === false ? "✗" : "–"} {STAGE_NAMES[s.name]}:
          </strong>{" "}
          {s.message || "Not tried."}
          {s.detail && s.ok === false && <span className="g-muted small"> ({s.detail})</span>}
        </li>
      ))}
    </ul>
  );
}

function modelChoices(p: ProviderView | undefined): string[] {
  if (!p) return [];
  return p.kind === "azure" ? p.deployments : p.models;
}

function GradingModel({ settings, onSave }: { settings: SettingsView; onSave: (g: Grading) => void }) {
  const g = settings.grading;
  const provider = settings.providers.find((p) => p.id === g.provider_id) ?? settings.providers[0];
  const choices = modelChoices(provider);
  const [typed, setTyped] = useState(g.model);
  useEffect(() => setTyped(g.model), [g.model]);
  const save = (patch: Partial<Grading>) => onSave({ ...g, provider_id: provider?.id ?? "", ...patch });
  return (
    <section className="g-card">
      <h3>Grading model</h3>
      {settings.providers.length > 1 && (
        <label className="g-field">
          Provider
          <select value={provider?.id ?? ""} onChange={(e) => save({ provider_id: e.target.value, model: "" })}>
            {settings.providers.map((p) => (
              <option key={p.id} value={p.id}>
                {p.label}
              </option>
            ))}
          </select>
        </label>
      )}
      {choices.length > 0 ? (
        <label className="g-field">
          Model
          <select value={choices.includes(g.model) ? g.model : ""} onChange={(e) => save({ model: e.target.value })}>
            <option value="" disabled>
              Choose a model
            </option>
            {groupModels(choices).map(([group, models]) =>
              group ? (
                <optgroup key={group} label={group}>
                  {models.map((m) => (
                    <option key={m} value={m}>
                      {m.slice(group.length + 1)}
                    </option>
                  ))}
                </optgroup>
              ) : (
                models.map((m) => (
                  <option key={m} value={m}>
                    {m}
                  </option>
                ))
              ),
            )}
          </select>
        </label>
      ) : (
        <label className="g-field">
          Model name
          <div className="g-row">
            <input value={typed} spellCheck={false} placeholder="Test the connection to list the models" onChange={(e) => setTyped(e.target.value)} />
            <button className="g-ghost" disabled={!typed.trim() || typed === g.model} onClick={() => save({ model: typed.trim() })}>
              Use
            </button>
          </div>
        </label>
      )}
      <p className="g-muted small">
        {g.model
          ? `Grading uses ${g.model}` +
            (g.reasoning === true ? `, with reasoning effort ${g.effort}` : g.reasoning === false ? ", which takes no reasoning effort" : "") +
            `, ${g.votes} votes per item and ${g.parallel} calls at a time. Test the connection after choosing another model.`
          : "Choose the model that grades."}
      </p>
    </section>
  );
}

function GradingOptions({ settings, onSave }: { settings: SettingsView; onSave: (g: Grading) => void }) {
  const g = settings.grading;
  return (
    <SideBox title="Grading options">
      <label className="g-field">
        Reasoning effort (models that take one)
        <select value={g.effort} onChange={(e) => onSave({ ...g, effort: e.target.value })}>
          {settings.efforts.map((x) => (
            <option key={x} value={x}>
              {x}
            </option>
          ))}
        </select>
      </label>
      <label className="g-field">
        Votes per item
        <select value={g.votes} onChange={(e) => onSave({ ...g, votes: Number(e.target.value) })}>
          <option value={1}>1: fastest, no confidence signal</option>
          <option value={3}>3</option>
          <option value={5}>5</option>
        </select>
      </label>
      <label className="g-field">
        Parallel calls
        <input
          type="number"
          min={1}
          max={32}
          defaultValue={g.parallel}
          onBlur={(e) => {
            const n = Math.min(32, Math.max(1, Number(e.target.value) || 1));
            if (n !== g.parallel) onSave({ ...g, parallel: n });
          }}
        />
      </label>
    </SideBox>
  );
}

function MessageOptions({ settings, onSave }: { settings: SettingsView; onSave: (m: MessageSettings) => void }) {
  const m = settings.messages;
  const provider = settings.providers.find((p) => p.id === (m.provider_id || settings.grading.provider_id));
  const choices = modelChoices(provider);
  const [typed, setTyped] = useState(m.model);
  useEffect(() => setTyped(m.model), [m.model]);
  const same = !m.provider_id && !m.model;
  return (
    <SideBox title="Message model">
      <p className="g-muted small">
        Writes the messages to students after Review.{" "}
        {m.resolved_model
          ? `Now: ${m.resolved_model}${m.reasoning ? `, ${m.effort} effort` : ""}${same ? " (the grading model)" : ""}.`
          : (m.blocked ?? "")}
      </p>
      {settings.providers.length > 1 && (
        <label className="g-field">
          Provider
          <select value={m.provider_id} onChange={(e) => onSave({ ...m, provider_id: e.target.value, model: "" })}>
            <option value="">The grading model's provider</option>
            {settings.providers.map((p) => (
              <option key={p.id} value={p.id}>
                {p.label}
              </option>
            ))}
          </select>
        </label>
      )}
      <label className="g-field">
        Model
        {choices.length > 0 ? (
          <select value={choices.includes(m.model) ? m.model : ""} onChange={(e) => onSave({ ...m, model: e.target.value })}>
            <option value="">{m.provider_id ? "Choose a model" : "The grading model"}</option>
            {choices.map((x) => (
              <option key={x} value={x}>
                {x}
              </option>
            ))}
          </select>
        ) : (
          <div className="g-row">
            <input value={typed} spellCheck={false} placeholder="Empty: the grading model" onChange={(e) => setTyped(e.target.value)} />
            <button className="g-ghost small" disabled={typed.trim() === m.model} onClick={() => onSave({ ...m, model: typed.trim() })}>
              Use
            </button>
          </div>
        )}
      </label>
      <label className="g-field">
        Reasoning effort (models that take one)
        <select value={m.effort} onChange={(e) => onSave({ ...m, effort: e.target.value })}>
          {settings.efforts.map((x) => (
            <option key={x} value={x}>
              {x}
            </option>
          ))}
        </select>
      </label>
      <p className="g-hint">A larger model at low effort writes clearer messages for little cost: one call per answer.</p>
    </SideBox>
  );
}

function ReviewOptions({ review, onSave }: { review: ReviewSettings; onSave: (r: ReviewSettings) => void }) {
  const field = (label: string, value: number, min: number, max: number, set: (n: number) => ReviewSettings, hint?: string) => (
    <label className="g-field">
      {label}
      <input
        type="number"
        min={min}
        max={max}
        defaultValue={value}
        onBlur={(e) => {
          const n = Math.min(max, Math.max(min, Number(e.target.value) || min));
          if (n !== value) onSave(set(n));
        }}
      />
      {hint && <span className="g-hint">{hint}</span>}
    </label>
  );
  return (
    <SideBox title="Review">
      {field("Flag an item below this vote agreement (%)", Math.round(review.threshold * 100), 50, 100,
        (n) => ({ ...review, threshold: n / 100 }), "80%: a 2-of-3 split is flagged.")}
      {field("Review at least this share of the answers (%)", Math.round(review.share * 100), 0, 100,
        (n) => ({ ...review, share: n / 100 }))}
      {field("... and at least this many answers", review.floor, 0, 1000, (n) => ({ ...review, floor: n }))}
      {field("Random answers, at least", review.least_random, 1, 1000, (n) => ({ ...review, least_random: n }),
        "They come first: most of the AI's mistakes are unanimous, so only random answers find them.")}
      <p className="g-hint">A review keeps the numbers it was made with; new ones apply to the next run's review.</p>
    </SideBox>
  );
}

function AddProvider({
  settings,
  onAdded,
  onError,
}: {
  settings: SettingsView;
  onAdded: (s: SettingsView, id: string) => void;
  onError: (m: string) => void;
}) {
  const [kind, setKind] = useState<Kind>("azure");
  const [name, setName] = useState("");
  const [address, setAddress] = useState("");
  const [apiVersion, setApiVersion] = useState(settings.azure_api_version);
  const [deployments, setDeployments] = useState("");
  const [key, setKey] = useState("");
  const [busy, setBusy] = useState(false);
  const add = async () => {
    setBusy(true);
    try {
      const saved = await saveProvider({
        kind,
        name,
        address: address || settings.kinds[kind].address,
        api_version: kind === "azure" ? apiVersion : "",
        deployments: kind === "azure" ? deployments.split(/[\n,]/).map((d) => d.trim()).filter(Boolean) : [],
        key: key || undefined,
      });
      setKey("");
      setName("");
      setAddress("");
      setDeployments("");
      onAdded(saved, saved.id);
    } catch (e) {
      onError(errMsg(e));
    } finally {
      setBusy(false);
    }
  };
  const plainHttp = address.trim().toLowerCase().startsWith("http://");
  return (
    <SideBox title="Add a provider">
      <label className="g-field">
        Kind
        <select value={kind} onChange={(e) => setKind(e.target.value as Kind)}>
          {(Object.keys(settings.kinds) as Kind[]).map((k) => (
            <option key={k} value={k}>
              {settings.kinds[k].label}
            </option>
          ))}
        </select>
      </label>
      <label className="g-field">
        Name (optional)
        <input value={name} onChange={(e) => setName(e.target.value)} placeholder={settings.kinds[kind].label} />
      </label>
      <label className="g-field">
        {kind === "azure" ? "Endpoint" : "Address"}
        <input
          value={address}
          spellCheck={false}
          onChange={(e) => setAddress(e.target.value)}
          placeholder={
            kind === "azure" ? "https://<resource>.openai.azure.com" : kind === "orion" ? settings.kinds.orion.address : "https://…/v1"
          }
        />
      </label>
      {plainHttp && <p className="g-warn">Plain http: the key and the answers travel unencrypted unless this is a tunnel on this PC.</p>}
      {kind === "azure" && (
        <>
          <label className="g-field">
            API version
            <input value={apiVersion} spellCheck={false} onChange={(e) => setApiVersion(e.target.value)} />
          </label>
          <label className="g-field">
            Deployment names (one per line)
            <textarea rows={2} value={deployments} spellCheck={false} onChange={(e) => setDeployments(e.target.value)} />
          </label>
        </>
      )}
      <label className="g-field">
        Key{settings.kinds[kind].needs_key ? "" : " (if the server needs one)"}
        <input type="password" autoComplete="off" spellCheck={false} value={key} onChange={(e) => setKey(e.target.value)} />
      </label>
      <button
        className="g-primary"
        disabled={busy || (kind !== "orion" && !address.trim()) || (settings.kinds[kind].needs_key && !key.trim())}
        onClick={add}
      >
        {busy ? "Saving…" : "Add and test"}
      </button>
    </SideBox>
  );
}
