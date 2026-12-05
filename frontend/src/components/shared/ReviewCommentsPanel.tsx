"use client";

import { useEffect, useMemo, useState } from "react";
import {
  createProjectComment,
  listProjectComments,
  reopenProjectComment,
  resolveProjectComment,
  type CommentTargetType,
  type ProjectComment,
} from "@/lib/api";
import { CheckCircle2, Loader2, MessageSquare, Paperclip, RotateCcw, Send } from "lucide-react";

interface ReviewCommentsPanelProps {
  projectId: string;
  targetType: CommentTargetType;
  targetId: string;
  targetLabel?: string;
  targetVersion?: string;
}

const statusLabels: Record<ProjectComment["status"], string> = {
  open: "待处理",
  in_progress: "处理中",
  resolved: "已解决",
  reopened: "已重新打开",
  wont_fix: "不处理",
};

export function ReviewCommentsPanel({
  projectId,
  targetType,
  targetId,
  targetLabel,
  targetVersion,
}: ReviewCommentsPanelProps) {
  const [show, setShow] = useState(false);
  const [comments, setComments] = useState<ProjectComment[]>([]);
  const [body, setBody] = useState("");
  const [assigneeId, setAssigneeId] = useState("");
  const [attachTarget, setAttachTarget] = useState(true);
  const [replyTo, setReplyTo] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const roots = useMemo(() => comments.filter((comment) => !comment.parent_id), [comments]);
  const replies = useMemo(() => {
    const result: Record<string, ProjectComment[]> = {};
    comments.filter((comment) => comment.parent_id).forEach((comment) => {
      const parentId = comment.parent_id || "";
      result[parentId] = [...(result[parentId] || []), comment];
    });
    return result;
  }, [comments]);

  const load = async () => {
    setLoading(true);
    setError(null);
    try {
      const response = await listProjectComments(projectId, { targetType, targetId });
      setComments(response.comments);
    } catch (err) {
      setError(err instanceof Error ? err.message : "评论加载失败");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (show) void load();
    // Reload when the selected shot changes or when the panel is opened.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [show, projectId, targetType, targetId]);

  const submit = async () => {
    const text = body.trim();
    if (!text) return;
    setBusy(true);
    setError(null);
    try {
      await createProjectComment(projectId, {
        target_type: targetType,
        target_id: targetId,
        target_version: targetVersion,
        body: text,
        parent_id: replyTo || undefined,
        assignee_id: assigneeId.trim() || undefined,
        references: attachTarget ? [{
          target_type: targetType,
          target_id: targetId,
          version: targetVersion,
          label: targetLabel || targetId,
        }] : [],
      });
      setBody("");
      setReplyTo(null);
      setAssigneeId("");
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "评论保存失败");
    } finally {
      setBusy(false);
    }
  };

  const changeStatus = async (comment: ProjectComment) => {
    setBusy(true);
    setError(null);
    try {
      if (comment.status === "resolved") await reopenProjectComment(projectId, comment.id);
      else await resolveProjectComment(projectId, comment.id);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "评论状态更新失败");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="bg-studio-panel rounded-lg border border-studio-border">
      <button
        onClick={() => setShow((value) => !value)}
        className="w-full flex items-center justify-between px-3 py-2 text-left"
      >
        <span className="flex items-center gap-1.5 text-xs font-semibold">
          <MessageSquare className="w-3.5 h-3.5 text-studio-accent" />
          Review comments
          {comments.length > 0 && <span className="text-[10px] text-studio-muted">({comments.length})</span>}
        </span>
        <span className="text-[10px] text-studio-muted">{show ? "收起" : "展开"}</span>
      </button>

      {show && (
        <div className="border-t border-studio-border p-3 space-y-3">
          {loading && <div className="text-[10px] text-studio-muted">加载评论中…</div>}
          {error && <p role="alert" className="text-[10px] text-studio-danger bg-studio-danger/10 p-1.5 rounded">{error}</p>}

          {!loading && roots.length === 0 && <p className="text-[10px] text-studio-muted">还没有评论。</p>}
          <div className="space-y-2">
            {roots.map((comment) => (
              <div key={comment.id} className="rounded-lg border border-studio-border/70 bg-studio-bg/40 p-2">
                <div className="flex items-center justify-between gap-2 mb-1">
                  <div className="flex items-center gap-1.5 text-[10px]">
                    <span className="font-medium text-studio-text">{comment.author.username}</span>
                    <span className={comment.status === "resolved" ? "text-green-400" : "text-yellow-400"}>{statusLabels[comment.status]}</span>
                    {comment.target_state.state === "stale" && <span className="text-orange-400">版本已变化</span>}
                    {comment.target_state.state === "missing" && <span className="text-red-400">目标已不存在</span>}
                  </div>
                  <button
                    onClick={() => void changeStatus(comment)}
                    disabled={busy}
                    className="text-[10px] text-studio-muted hover:text-studio-accent disabled:opacity-40"
                    title={comment.status === "resolved" ? "重新打开" : "标记为已解决"}
                  >
                    {comment.status === "resolved" ? <RotateCcw className="w-3 h-3" /> : <CheckCircle2 className="w-3 h-3" />}
                  </button>
                </div>
                <p className="text-xs text-studio-text whitespace-pre-wrap break-words">{comment.body}</p>
                <div className="mt-1 flex flex-wrap items-center gap-2 text-[9px] text-studio-muted">
                  {comment.assignee_id && <span>指派：{comment.assignee_id}</span>}
                  {comment.references.length > 0 && <span className="inline-flex items-center gap-0.5"><Paperclip className="w-2.5 h-2.5" />{comment.references.length} 个引用</span>}
                  <button onClick={() => setReplyTo(comment.id)} className="hover:text-studio-accent">回复</button>
                </div>
                {(replies[comment.id] || []).map((reply) => (
                  <div key={reply.id} className="mt-2 ml-3 border-l-2 border-studio-border pl-2">
                    <div className="text-[9px] text-studio-muted mb-0.5">{reply.author.username} · {statusLabels[reply.status]}</div>
                    <p className="text-[11px] whitespace-pre-wrap break-words">{reply.body}</p>
                  </div>
                ))}
              </div>
            ))}
          </div>

          {replyTo && <div className="text-[10px] text-studio-muted">正在回复一条评论 <button onClick={() => setReplyTo(null)} className="text-studio-accent hover:underline">取消</button></div>}
          <textarea
            value={body}
            onChange={(event) => setBody(event.target.value)}
            rows={3}
            placeholder={replyTo ? "写下回复…" : "写下审核意见、问题或修改要求…"}
            className="w-full bg-studio-bg border border-studio-border rounded-lg p-2 text-xs resize-none focus:outline-none focus:border-studio-accent"
          />
          <div className="flex flex-wrap items-center gap-2">
            <input
              value={assigneeId}
              onChange={(event) => setAssigneeId(event.target.value)}
              placeholder="指派用户 ID（可选）"
              className="flex-1 min-w-[150px] bg-studio-bg border border-studio-border rounded px-2 py-1 text-[10px] focus:outline-none focus:border-studio-accent"
            />
            <label className="flex items-center gap-1 text-[10px] text-studio-muted">
              <input type="checkbox" checked={attachTarget} onChange={(event) => setAttachTarget(event.target.checked)} />
              附加当前版本
            </label>
            <button
              onClick={() => void submit()}
              disabled={busy || !body.trim()}
              className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded bg-studio-accent text-white text-[10px] disabled:opacity-40"
            >
              {busy ? <Loader2 className="w-3 h-3 animate-spin" /> : <Send className="w-3 h-3" />}
              发送
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
