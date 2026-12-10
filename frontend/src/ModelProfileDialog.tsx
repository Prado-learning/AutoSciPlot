import { Eye, EyeOff, Loader2, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import type { FormEvent } from "react";

import { saveModelProfile, testModelProfile } from "./api";
import type { ModelProfile, ModelProfileDraft } from "./types";

function preset(provider: ModelProfileDraft["provider"]): ModelProfileDraft {
  if (provider === "stepfun") {
    return {
      provider,
      name: "StepFun",
      model: "step-3.5-flash",
      base_url: "https://api.stepfun.com/v1",
      api_key: ""
    };
  }
  return { provider, name: "", model: "", base_url: "", api_key: "" };
}

interface ModelProfileDialogProps {
  onClose: () => void;
  onSaved: (profile: ModelProfile) => void;
}

export default function ModelProfileDialog({ onClose, onSaved }: ModelProfileDialogProps) {
  const dialog = useRef<HTMLDialogElement>(null);
  const form = useRef<HTMLFormElement>(null);
  const providerField = useRef<HTMLSelectElement>(null);
  const request = useRef<AbortController | null>(null);
  const [draft, setDraft] = useState(() => preset("stepfun"));
  const [showKey, setShowKey] = useState(false);
  const [pending, setPending] = useState<"testing" | "saving" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [testedModel, setTestedModel] = useState<string | null>(null);

  useEffect(() => {
    dialog.current?.showModal();
    providerField.current?.focus();
    return () => request.current?.abort();
  }, []);

  function changeDraft(next: ModelProfileDraft) {
    setDraft(next);
    setError(null);
    setTestedModel(null);
  }

  async function send(mode: "testing" | "saving") {
    if (!form.current?.reportValidity() || pending) return;
    const payload: ModelProfileDraft = {
      provider: draft.provider,
      name: draft.name.trim(),
      base_url: draft.base_url.trim(),
      api_key: draft.api_key.trim(),
      model: draft.model.trim()
    };
    if (!payload.name || !payload.api_key || !payload.model) {
      setError("请填写配置名称、API Key 和模型 ID。");
      return;
    }
    const controller = new AbortController();
    request.current = controller;
    setPending(mode);
    setError(null);
    setTestedModel(null);
    try {
      if (mode === "testing") {
        const result = await testModelProfile(payload, controller.signal);
        if (!controller.signal.aborted) setTestedModel(result.model);
      } else {
        const profile = await saveModelProfile(payload, controller.signal);
        if (!controller.signal.aborted) {
          onSaved(profile);
          dialog.current?.close();
        }
      }
    } catch (cause) {
      if (!controller.signal.aborted) {
        setError(cause instanceof Error ? cause.message : "模型配置请求失败，请重试。");
      }
    } finally {
      if (!controller.signal.aborted) setPending(null);
    }
  }

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void send("saving");
  }

  return (
    <dialog className="model-dialog" ref={dialog} onClose={onClose} aria-labelledby="model-dialog-title">
      <header className="model-dialog-header">
        <div>
          <h2 id="model-dialog-title">添加模型</h2>
          <p>StepFun 或 OpenAI 兼容的第三方平台</p>
        </div>
        <button className="icon-button" type="button" aria-label="关闭模型设置" onClick={() => dialog.current?.close()}>
          <X size={18} aria-hidden="true" />
        </button>
      </header>

      <form ref={form} onSubmit={handleSubmit} className="model-form" aria-busy={pending !== null}>
        <fieldset disabled={pending !== null} className="model-fields">
          <label className="field">
            <span>提供商</span>
            <select
              ref={providerField}
              value={draft.provider}
              onChange={(event) => {
                setShowKey(false);
                changeDraft(preset(event.target.value === "custom" ? "custom" : "stepfun"));
              }}
            >
              <option value="stepfun">StepFun · 阶跃星辰</option>
              <option value="custom">自定义 · OpenAI 兼容</option>
            </select>
          </label>

          <label className="field">
            <span>配置名称</span>
            <input
              value={draft.name}
              onChange={(event) => changeDraft({ ...draft, name: event.target.value })}
              placeholder="例如研究模型"
              required
              maxLength={80}
            />
          </label>

          <label className="field model-field-wide">
            <span>接口地址</span>
            <input
              type="url"
              spellCheck={false}
              value={draft.base_url}
              onChange={(event) => changeDraft({ ...draft, base_url: event.target.value })}
              placeholder="https://relay.example.com/v1"
              aria-describedby="model-endpoint-help"
              required
              maxLength={2048}
            />
            <small id="model-endpoint-help">可填写 Base URL 或完整的 /chat/completions 地址。</small>
          </label>

          <div className="field model-field-wide">
            <label htmlFor="model-api-key"><span>API Key</span></label>
            <div className="key-field">
              <input
                id="model-api-key"
                type={showKey ? "text" : "password"}
                autoComplete="off"
                spellCheck={false}
                value={draft.api_key}
                onChange={(event) => changeDraft({ ...draft, api_key: event.target.value })}
                aria-describedby="model-key-help"
                required
                maxLength={4096}
              />
              <button
                type="button"
                className="key-toggle"
                aria-label={showKey ? "隐藏 API Key" : "显示 API Key"}
                onClick={() => setShowKey(!showKey)}
              >
                {showKey ? <EyeOff size={18} aria-hidden="true" /> : <Eye size={18} aria-hidden="true" />}
              </button>
            </div>
            <small id="model-key-help">保存后由服务端管理密钥。</small>
          </div>

          <label className="field model-field-wide">
            <span>模型 ID</span>
            <input
              spellCheck={false}
              value={draft.model}
              onChange={(event) => changeDraft({ ...draft, model: event.target.value })}
              placeholder="填写提供商或中转平台给出的模型 ID"
              required
              maxLength={200}
            />
          </label>
        </fieldset>

        {error ? <p className="inline-error" role="alert">{error}</p> : null}
        {testedModel ? <p className="model-test-success" role="status">连接成功 · {testedModel}</p> : null}

        <div className="model-dialog-footer">
          <button type="button" className="secondary-button" onClick={() => void send("testing")} disabled={pending !== null}>
            {pending === "testing" ? "测试中…" : "测试连接"}
          </button>
          <div className="modal-submit-buttons">
            <button type="button" className="secondary-button" onClick={() => dialog.current?.close()}>取消</button>
            <button type="submit" className="primary-button" disabled={pending !== null}>
              {pending === "saving" ? <Loader2 className="spin" size={16} aria-hidden="true" /> : null}
              {pending === "saving" ? "保存中…" : "保存模型"}
            </button>
          </div>
        </div>
      </form>
    </dialog>
  );
}
