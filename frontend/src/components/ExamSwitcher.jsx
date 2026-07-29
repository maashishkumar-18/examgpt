import React, { useState, useEffect, useCallback } from 'react';
import { listExams, createExam, activateExam } from '../api';

// Compact widget, like a chat-thread switcher: shows the active Exam,
// lets you switch to another one, or start a new one. Lives in the
// Sidebar so it's always visible regardless of which page you're on.
function ExamSwitcher({ onExamChange }) {
  const [exams, setExams] = useState([]);
  const [open, setOpen] = useState(false);
  const [creating, setCreating] = useState(false);
  const [newTitle, setNewTitle] = useState('');
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    return listExams().then((res) => {
      setExams(res.data || []);
      return res.data || [];
    }).catch(() => []);
  }, []);

  useEffect(() => { load(); }, [load]);

  const activeExam = exams.find((e) => e.is_active);

  const handleSwitch = async (examId) => {
    if (busy || examId === activeExam?.exam_id) { setOpen(false); return; }
    setBusy(true);
    try {
      await activateExam(examId);
      await load();
      setOpen(false);
      if (onExamChange) onExamChange(examId);
    } catch (err) {
      alert(err.response?.data?.detail || 'Failed to switch exam');
    }
    setBusy(false);
  };

  const handleCreate = async () => {
    if (!newTitle.trim() || busy) return;
    setBusy(true);
    try {
      const res = await createExam(newTitle.trim());
      setNewTitle('');
      setCreating(false);
      await load();
      setOpen(false);
      if (onExamChange) onExamChange(res.data.exam_id);
    } catch (err) {
      alert(err.response?.data?.detail || 'Failed to create exam');
    }
    setBusy(false);
  };

  return (
    <div style={{ position: 'relative', padding: '0 20px 16px' }}>
      <button
        onClick={() => setOpen((v) => !v)}
        style={{
          width: '100%', textAlign: 'left', padding: '10px 12px',
          backgroundColor: '#16213e', color: '#fff', border: '1px solid #333',
          borderRadius: '6px', cursor: 'pointer', fontSize: '13px',
        }}
      >
        <div style={{ fontSize: '11px', color: '#888', marginBottom: '2px' }}>Current Exam</div>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
          <span>{activeExam?.title || 'No exam selected'}</span>
          <span style={{ color: '#888' }}>{open ? '▲' : '▼'}</span>
        </div>
      </button>

      {open && (
        <div style={{
          position: 'absolute', top: '100%', left: '20px', right: '20px', zIndex: 10,
          backgroundColor: '#16213e', border: '1px solid #333', borderRadius: '6px',
          marginTop: '4px', maxHeight: '300px', overflowY: 'auto',
        }}>
          {exams.map((exam) => (
            <button
              key={exam.exam_id}
              onClick={() => handleSwitch(exam.exam_id)}
              disabled={busy}
              style={{
                display: 'block', width: '100%', textAlign: 'left', padding: '10px 12px',
                border: 'none', borderBottom: '1px solid #222',
                backgroundColor: exam.is_active ? '#1a1a2e' : 'transparent',
                color: exam.is_active ? '#fff' : '#aaa', cursor: 'pointer', fontSize: '13px',
              }}
            >
              {exam.is_active ? '● ' : ''}{exam.title}
              <div style={{ fontSize: '11px', color: '#666' }}>
                {exam.current_stage} · {exam.topics_completed}/{exam.total_topics} topics
              </div>
            </button>
          ))}

          <div style={{ padding: '10px 12px' }}>
            {creating ? (
              <div style={{ display: 'flex', gap: '4px', minWidth: 0 }}>
                <input
                  autoFocus
                  value={newTitle}
                  onChange={(e) => setNewTitle(e.target.value)}
                  placeholder="e.g. DBMS Endsem"
                  onKeyDown={(e) => { if (e.key === 'Enter') handleCreate(); }}
                  style={{ flex: 1, minWidth: 0, padding: '6px', fontSize: '13px', boxSizing: 'border-box' }}
                />
                <button onClick={handleCreate} disabled={busy || !newTitle.trim()} style={{ fontSize: '13px', flexShrink: 0 }}>Add</button>
              </div>
            ) : (
              <button
                onClick={() => setCreating(true)}
                style={{
                  width: '100%', padding: '8px', border: '1px dashed #555', borderRadius: '4px',
                  backgroundColor: 'transparent', color: '#e94560', cursor: 'pointer', fontSize: '13px',
                }}
              >
                + New Exam
              </button>
            )}
          </div>
        </div>
      )}
    </div>
  );
}

export default ExamSwitcher;
