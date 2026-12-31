import { memo, useCallback, useContext, useMemo, useState } from 'react';
import { useAtomValue } from 'jotai';
import {
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  CornerDownLeft,
  Send,
  SlidersHorizontal,
} from 'lucide-react';
import type { TMessageContentParts } from 'librechat-data-provider';
import { ChatContext, useOptionalChatFormContext } from '~/Providers';
import {
  activeVisionCategoryAtom,
  applyVisionCategoryPrefix,
} from '~/components/VisionParamModal/VisionCategorySelector';
import { mainTextareaId } from '~/common';
import {
  buildFollowUpReplyText,
  EMPTY_FOLLOW_UP_VALUES,
  extractVisionFollowUp,
  getUnknownMissingFields,
  type FollowUpFormValues,
  type VisionFollowUpPrompt,
} from './followUp';
import VisionFollowUpFields from './VisionFollowUpFields';

interface VisionFollowUpCardProps {
  content?: Array<TMessageContentParts | undefined>;
  isSubmitting?: boolean;
  isLatestMessage?: boolean;
  conversationId?: string | null;
  messageId?: string;
}

const VisionFollowUpCardInner = memo(
  ({
    prompt,
    isLatestMessage,
  }: {
    prompt: VisionFollowUpPrompt;
    isLatestMessage: boolean;
  }) => {
    const chatContext = useContext(ChatContext);
    const formMethods = useOptionalChatFormContext();
    const activeVisionCategory = useAtomValue(activeVisionCategoryAtom);

    const [values, setValues] = useState<FollowUpFormValues>(EMPTY_FOLLOW_UP_VALUES);
    const [submitted, setSubmitted] = useState(false);
    const [expanded, setExpanded] = useState(isLatestMessage);
    const [validationHint, setValidationHint] = useState<string | null>(null);

    const fields = useMemo(() => new Set(prompt.missingFields), [prompt.missingFields]);
    const unknownFields = useMemo(
      () => getUnknownMissingFields(prompt.missingFields),
      [prompt.missingFields],
    );

    const setField = useCallback(
      <K extends keyof FollowUpFormValues>(key: K, value: FollowUpFormValues[K]) => {
        setValidationHint(null);
        setValues((prev) => ({ ...prev, [key]: value }));
      },
      [],
    );

    const setFovPreset = useCallback((x: string, y: string) => {
      setValidationHint(null);
      setValues((prev) => ({ ...prev, fovX: x, fovY: y }));
    }, []);

    const setDynamicField = useCallback((key: string, value: string) => {
      setValidationHint(null);
      setValues((prev) => ({
        ...prev,
        dynamicFields: { ...prev.dynamicFields, [key]: value },
      }));
    }, []);

    const buildValidatedText = useCallback((): string | null => {
      if (values.motionMode === 'moving' && !values.motionSpeed.trim() && !values.taktS.trim()) {
        setValidationHint('选择“流水线运动飞拍”时，请填写运动速度（mm/s）或生产节拍（秒/件）。');
        return null;
      }
      const replyText = buildFollowUpReplyText(values, prompt);
      if (!replyText) {
        setValidationHint('请至少填写或点选一项参数后再提交，您也可以直接在下方对话框打字回复。');
        return null;
      }
      setValidationHint(null);
      return applyVisionCategoryPrefix(replyText, activeVisionCategory);
    }, [values, prompt, activeVisionCategory]);

    const handleFillComposer = useCallback(() => {
      const replyText = buildValidatedText();
      if (!replyText || !formMethods) {
        return;
      }
      formMethods.setValue('text', replyText, { shouldValidate: true, shouldDirty: true });
      requestAnimationFrame(() => {
        const el = document.getElementById(mainTextareaId) as HTMLTextAreaElement | null;
        el?.focus();
      });
    }, [buildValidatedText, formMethods]);

    const handleDirectSubmit = useCallback(() => {
      const replyText = buildValidatedText();
      if (!replyText) {
        return;
      }
      if (chatContext?.ask) {
        const res = chatContext.ask({ text: replyText });
        if (res !== false) {
          formMethods?.reset();
          setSubmitted(true);
          setExpanded(false);
          return;
        }
      }
      handleFillComposer();
    }, [buildValidatedText, chatContext, formMethods, handleFillComposer]);

    const isCollapsibleOnly = !isLatestMessage || submitted;
    const isBodyVisible = isLatestMessage && !submitted ? true : expanded;

    if (isCollapsibleOnly && !isBodyVisible) {
      return (
        <div
          className="border-border-light bg-surface-secondary/50 mt-2.5 flex items-center justify-between gap-2 rounded-xl border px-3 py-2 text-xs"
          data-testid="vision-followup-card-collapsed"
        >
          <div className="text-text-secondary flex min-w-0 items-center gap-2">
            {submitted ? (
              <CheckCircle2 className="text-status-success size-3.5 shrink-0" />
            ) : (
              <SlidersHorizontal className="text-link size-3.5 shrink-0" />
            )}
            <span className="truncate">
              {submitted
                ? '已提交补充选型参数，正在继续核算与选型'
                : `快捷补参卡片（待补 ${prompt.missingFields.length} 项核心参数）`}
            </span>
          </div>
          {!submitted && (
            <button
              type="button"
              onClick={() => setExpanded(true)}
              className="text-text-secondary hover:text-text-primary inline-flex shrink-0 items-center gap-1 rounded-md px-2 py-0.5 text-xs transition-colors"
            >
              <span>展开补填</span>
              <ChevronDown className="size-3.5" />
            </button>
          )}
        </div>
      );
    }

    return (
      <div
        className="border-border-medium bg-surface-secondary/70 mt-3 rounded-xl border p-3.5"
        data-testid="vision-followup-card"
      >
        <div className="flex items-start justify-between gap-2">
          <div className="flex min-w-0 items-start gap-2.5">
            <div className="bg-link/10 text-link mt-0.5 flex size-8 shrink-0 items-center justify-center rounded-lg">
              <SlidersHorizontal className="size-4" />
            </div>
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-text-primary text-sm font-semibold">快捷补充选型参数</span>
                <span className="bg-link/10 text-link rounded-full px-2 py-0.5 text-[11px] font-medium">
                  待确认 {prompt.missingFields.length} 项
                </span>
              </div>
              <p className="text-text-secondary mt-0.5 text-xs">
                可直接点选或填入下方参数一键提交，未填项留空即可，也支持继续在下方输入框自由对话。
              </p>
            </div>
          </div>
          {!isLatestMessage && (
            <button
              type="button"
              onClick={() => setExpanded(false)}
              className="text-text-secondary hover:text-text-primary inline-flex shrink-0 items-center gap-0.5 rounded-md px-1.5 py-0.5 text-xs"
            >
              <span>收起</span>
              <ChevronUp className="size-3.5" />
            </button>
          )}
        </div>

        <VisionFollowUpFields
          prompt={prompt}
          fields={fields}
          unknownFields={unknownFields}
          values={values}
          onFieldChange={setField}
          onFovPreset={setFovPreset}
          onDynamicFieldChange={setDynamicField}
        />

        {validationHint && (
          <p className="text-status-warning mt-2 text-xs" role="alert">
            {validationHint}
          </p>
        )}

        <div className="mt-3 flex flex-wrap items-center justify-end gap-2">
          {formMethods && (
            <button
              type="button"
              onClick={handleFillComposer}
              className="border-border-medium bg-surface-primary text-text-secondary hover:bg-surface-hover hover:text-text-primary inline-flex items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-medium transition-colors"
            >
              <CornerDownLeft className="size-3.5" />
              填入输入框微调
            </button>
          )}
          <button
            type="button"
            onClick={handleDirectSubmit}
            data-testid="vision-followup-submit"
            className="bg-surface-inverted text-text-inverted inline-flex items-center gap-1.5 rounded-lg px-3.5 py-1.5 text-xs font-medium transition-opacity hover:opacity-90"
          >
            <Send className="size-3.5" />
            提交补充参数
          </button>
        </div>
      </div>
    );
  },
);

VisionFollowUpCardInner.displayName = 'VisionFollowUpCardInner';

const VisionFollowUpCard = memo(
  ({
    content,
    isSubmitting = false,
    isLatestMessage = false,
    messageId,
  }: VisionFollowUpCardProps) => {
    const prompt = useMemo(() => extractVisionFollowUp(content), [content]);

    if (!prompt || isSubmitting) {
      return null;
    }

    return (
      <VisionFollowUpCardInner
        key={`${messageId ?? 'msg'}-${prompt.id}`}
        prompt={prompt}
        isLatestMessage={isLatestMessage}
      />
    );
  },
);

VisionFollowUpCard.displayName = 'VisionFollowUpCard';

export default VisionFollowUpCard;
