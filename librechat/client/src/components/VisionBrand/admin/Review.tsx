import { useState } from 'react';
import { Button, Input } from '@librechat/client';
import { useMutation, useQuery } from '@tanstack/react-query';
import { SELECT_CLASS, TEXTAREA_CLASS } from './ui';
import { useLocalize } from '~/hooks';
import { adminFetch } from './api';

type Kind = 'knowledge' | 'exclusive' | 'weights' | 'skill' | 'prompt';
type Action = 'preview' | 'approve' | 'cancel' | 'reject';
type Scope = { documents: string[]; pairs: string[]; skills: string[] };
type Preview = {
  ticket: string;
  target: string;
  source: string;
  current: string;
  current_source?: string;
  proposed: string;
  version: string;
  impact: string;
};
type Props = {
  token?: string;
  kind: Kind;
  weights?: Record<string, number>;
  initial?: string;
  source?: string;
  feedback?: number;
  onDone: (message: string) => void;
};
const endpoint = '/api/admin/review';

export function Review(props: Props) {
  const { token, kind, feedback } = props;
  const t = useLocalize();
  const query = useQuery({
    queryKey: ['admin-managed-targets'],
    queryFn: async () => (await adminFetch<Scope>(endpoint, token)).data,
    cacheTime: 0,
    enabled: kind !== 'weights',
  });
  const choices = {
    knowledge: query.data?.documents,
    exclusive: query.data?.pairs,
    weights: ['selection_weights'],
    skill: query.data?.skills,
    prompt: query.data?.skills,
  }[kind];
  if (kind !== 'weights' && query.isLoading) return <p>{t('com_ui_loading')}</p>;
  if (!choices?.length) return <p role="status">{t('com_review_missing')}</p>;
  return <Target key={JSON.stringify([kind, feedback, choices])} {...props} choices={choices} />;
}

type TargetProps = Props & { choices: string[] };

function Target(props: TargetProps) {
  const [target, setTarget] = useState(props.choices[0]);
  return (
    <Editor
      key={JSON.stringify([props.source, props.initial, props.weights])}
      {...props}
      target={target}
      setTarget={setTarget}
    />
  );
}

function Editor({
  token,
  kind,
  source,
  initial,
  feedback,
  weights,
  onDone,
  choices,
  target,
  setTarget,
}: TargetProps & { target: string; setTarget: (value: string) => void }) {
  const t = useLocalize();
  const [value, setValue] = useState(initial ?? '');
  const [origin, setOrigin] = useState(source ?? '');
  const [preview, setPreview] = useState<Preview>();
  const [notice, setNotice] = useState('');
  const request = useMutation({
    mutationFn: (action: Action) =>
      adminFetch<Preview>(endpoint, token, {
        method: 'POST',
        body: JSON.stringify({
          action,
          ticket: preview?.ticket,
          change: { kind, target, weights, value, source: origin, feedback },
        }),
      }),
    onSuccess: ({ data, message }, action) => {
      setNotice(message);
      setPreview(action === 'preview' ? data : undefined);
      if (action === 'approve' || (feedback && action === 'reject')) onDone(message);
    },
    onError: (error: Error) => {
      setPreview(undefined);
      setNotice(error.message);
    },
  });
  const labels = {
    knowledge: t('com_review_knowledge'),
    weights: t('com_review_weights'),
    exclusive: t('com_review_pair'),
    skill: t('com_review_skill'),
    prompt: t('com_review_prompt'),
  };
  return (
    <fieldset
      disabled={request.isLoading}
      className="border-border-medium flex min-w-0 flex-col gap-3 rounded-lg border p-4"
    >
      <legend className="px-2 font-semibold">
        {labels[kind]} {feedback ? '#' + feedback : ''}
      </legend>
      {!preview && (
        <>
          {kind !== 'weights' && (
            <select
              className={SELECT_CLASS}
              value={target}
              aria-label={t('com_review_target')}
              onChange={(e) => {
                setTarget(e.target.value);
                if (kind !== 'knowledge' || !initial) setValue('');
                setPreview(undefined);
                setNotice('');
              }}
            >
              {choices.map((k) => (
                <option key={k}>{k}</option>
              ))}
            </select>
          )}
          {kind === 'knowledge' && (
            <Input
              value={origin}
              aria-label={t('com_review_source')}
              placeholder={t('com_review_source')}
              onChange={(e) => setOrigin(e.target.value)}
            />
          )}
          {kind === 'exclusive' ? (
            <select
              value={value}
              aria-label={labels[kind]}
              className={SELECT_CLASS}
              onChange={(e) => setValue(e.target.value)}
            >
              <option value="">{t('com_review_mode')}</option>
              {['area', 'line', 'rotary', 'reader', '3d'].map((m) => (
                <option key={m}>{m}</option>
              ))}
            </select>
          ) : (
            kind !== 'weights' && (
              <textarea
                className={TEXTAREA_CLASS}
                rows={5}
                aria-label={labels[kind]}
                value={value}
                onChange={(e) => setValue(e.target.value)}
                placeholder={t('com_review_edit')}
              />
            )
          )}
          <Button
            type="button"
            disabled={kind !== 'weights' && !value.trim()}
            onClick={() => request.mutate('preview')}
          >
            {t('com_review_preview')}
          </Button>
        </>
      )}
      {preview && (
        <>
          <strong>
            {preview.target} · v{preview.version} {preview.source}
          </strong>
          <p>{preview.impact}</p>
          <div className="grid gap-2 lg:grid-cols-2">
            {[t('com_review_current'), t('com_review_proposed')].map((name, i) => (
              <div key={name} className="bg-surface-tertiary min-w-0 rounded-lg p-3">
                <strong>{name}</strong>
                <p className="break-words whitespace-pre-wrap">
                  {kind === 'knowledge' && (
                    <span className="block">
                      {i === 0 ? preview.current_source : preview.source}
                    </span>
                  )}
                  {i === 0 ? preview.current || '—' : preview.proposed}
                </p>
              </div>
            ))}
          </div>
          <div className="flex flex-wrap gap-2">
            <Button type="button" onClick={() => request.mutate('approve')}>
              {t('com_review_approve')}
            </Button>
            <Button type="button" variant="outline" onClick={() => request.mutate('reject')}>
              {t('com_review_reject')}
            </Button>
            <Button type="button" variant="outline" onClick={() => request.mutate('cancel')}>
              {t('com_review_cancel')}
            </Button>
          </div>
        </>
      )}
      <p role="status">{request.isLoading ? t('com_ui_loading') : notice}</p>
    </fieldset>
  );
}
