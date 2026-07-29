import React, { useState, useEffect, useCallback } from 'react';
import {
  generatePlan, getPlan, getTodayTasks, getNextTopic, getTopics, completeTask, skipTask,
  getPlanProgress, regeneratePlan, getActiveExam, getExamPattern, setExamPattern,
} from '../api';

function Planner({ onContinue }) {
  const [plan, setPlan] = useState(null);
  const [today, setToday] = useState(null);
  const [nextTopic, setNextTopic] = useState(null);
  const [topics, setTopics] = useState([]);
  const [progress, setProgress] = useState(null);
  const [examDate, setExamDate] = useState('');
  const [loading, setLoading] = useState(false);
  const [regenerating, setRegenerating] = useState(false);

  const topicNameById = topics.reduce((acc, t) => {
    acc[t.topic_id] = t;
    return acc;
  }, {});

  const loadAll = useCallback(() => {
    getPlan().then((res) => setPlan(res.data)).catch(() => {});
    getTodayTasks().then((res) => setToday(res.data)).catch(() => {});
    getNextTopic().then((res) => setNextTopic(res.data)).catch(() => {});
    getTopics().then((res) => setTopics(res.data || [])).catch(() => {});
    getPlanProgress().then((res) => setProgress(res.data)).catch(() => {});
  }, []);

  useEffect(() => { loadAll(); }, [loadAll]);

  const handleGenerate = async () => {
    setLoading(true);
    try {
      const res = await generatePlan(examDate ? { exam_date: examDate } : {});
      setPlan(res.data);
      loadAll();
    } catch (err) {
      alert(err.response?.data?.detail || 'Failed to generate plan');
    }
    setLoading(false);
  };

  const handleRegenerate = async () => {
    setRegenerating(true);
    try {
      const res = await regeneratePlan();
      setPlan(res.data);
      loadAll();
    } catch (err) {
      alert(err.response?.data?.detail || 'Failed to regenerate plan');
    }
    setRegenerating(false);
  };

  const handleComplete = async (topicId) => {
    await completeTask(topicId);
    loadAll();
  };

  const handleSkip = async (topicId) => {
    await skipTask(topicId);
    loadAll();
  };

  const displayName = (topicId) => topicNameById[topicId]?.topic_name || topicId;
  const conceptCount = (topicId) => topicNameById[topicId]?.concepts?.length || 0;

  return (
    <div>
      <h1>Study Planner</h1>

      {!plan ? (
        <div style={{ marginTop: '20px', padding: '16px', backgroundColor: '#fff', borderRadius: '8px' }}>
          <h3>Generate Study Plan</h3>
          <input
            type="date"
            value={examDate}
            onChange={(e) => setExamDate(e.target.value)}
            placeholder="Exam Date (optional)"
          />
          <button onClick={handleGenerate} disabled={loading} style={{ marginLeft: '8px' }}>
            {loading ? 'Generating...' : 'Generate Plan'}
          </button>
        </div>
      ) : (
        <div>
          <div style={{ marginTop: '20px', display: 'grid', gridTemplateColumns: 'repeat(3, 1fr)', gap: '16px' }}>
            <StatCard label="Topics" value={plan.total_topics} />
            <StatCard label="Est. Hours" value={`${plan.total_hours}h`} />
            <StatCard label="Progress" value={`${plan.progress_percentage}%`} />
          </div>

          {progress && (
            <div style={{ marginTop: '16px', padding: '16px', backgroundColor: '#fff', borderRadius: '8px', display: 'flex', gap: '24px', flexWrap: 'wrap', fontSize: '14px' }}>
              <span>🎯 Readiness: <strong>{(progress.readiness * 100).toFixed(0)}%</strong></span>
              <span>🏆 Mastered: <strong>{progress.topics_mastered}</strong></span>
              <span>📖 In progress: <strong>{progress.topics_in_progress}</strong></span>
              <span>⬜ Not started: <strong>{progress.topics_not_started}</strong></span>
              {progress.estimated_completion_date && (
                <span>📅 Est. completion: <strong>{new Date(progress.estimated_completion_date).toLocaleDateString()}</strong></span>
              )}
              <button onClick={handleRegenerate} disabled={regenerating} style={{ marginLeft: 'auto' }}>
                {regenerating ? 'Regenerating…' : '🔄 Regenerate Plan'}
              </button>
            </div>
          )}

          {topics.length > 0 && (
            <div style={{ marginTop: '20px' }}>
              <h3>📚 Topics & Concepts</h3>
              <ul>
                {topics.map((t) => (
                  <li key={t.topic_id} style={{ marginBottom: '6px' }}>
                    <strong>{t.topic_name}</strong>
                    {t.chapter ? ` (${t.chapter})` : ''} — {t.concepts.length} concept{t.concepts.length === 1 ? '' : 's'}
                  </li>
                ))}
              </ul>
            </div>
          )}

          {today && (
            <div style={{ marginTop: '20px' }}>
              <h3>📅 Today's Tasks</h3>
              {today.topics?.length > 0 ? (
                <ul>
                  {today.topics.map((topic) => (
                    <li key={topic.topic_id} style={{ marginBottom: '8px' }}>
                      {displayName(topic.topic_id)} ({conceptCount(topic.topic_id)} concepts) — {(topic.mastery * 100).toFixed(0)}%
                      <button onClick={() => handleComplete(topic.topic_id)} style={{ marginLeft: '8px' }}>✓ Complete</button>
                      <button onClick={() => handleSkip(topic.topic_id)} style={{ marginLeft: '4px' }}>Skip</button>
                    </li>
                  ))}
                </ul>
              ) : (
                <p>No tasks today. {nextTopic ? `Next: ${nextTopic.topic_name}` : 'All done!'}</p>
              )}
            </div>
          )}

          {plan.daily_schedule?.length > 0 && (
            <div style={{ marginTop: '20px' }}>
              <h3>Upcoming Schedule</h3>
              {plan.daily_schedule.slice(0, 7).map((day) => (
                <div key={day.date} style={{ padding: '8px', borderBottom: '1px solid #eee' }}>
                  <strong>{day.date} ({day.day_of_week})</strong>: {day.topics.length} topics, {day.total_hours}h
                </div>
              ))}
            </div>
          )}

          <ExamPatternForm />

          {onContinue && (
            <div style={{ marginTop: '24px', textAlign: 'right' }}>
              <button
                onClick={onContinue}
                style={{ padding: '10px 20px', backgroundColor: '#e94560', color: '#fff', border: 'none', borderRadius: '6px', fontWeight: 'bold', cursor: 'pointer' }}
              >
                Continue to Self-Assessment →
              </button>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

// Marks-per-question pattern for this Exam — makes generated answers
// (in Learning) marks-aware once set. Entirely optional.
function ExamPatternForm() {
  const [examId, setExamId] = useState(null);
  const [brackets, setBrackets] = useState([{ marks: 5, count: 1 }]);
  const [totalMarks, setTotalMarks] = useState('');
  const [answerStyle, setAnswerStyle] = useState('');
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);

  useEffect(() => {
    getActiveExam().then((exam) => {
      if (!exam) return;
      setExamId(exam.exam_id);
      getExamPattern(exam.exam_id).then((res) => {
        const data = res.data;
        if (data.question_brackets?.length) setBrackets(data.question_brackets);
        if (data.total_marks) setTotalMarks(String(data.total_marks));
        if (data.default_answer_style) setAnswerStyle(data.default_answer_style);
      }).catch(() => {});
    }).catch(() => {});
  }, []);

  const updateBracket = (i, field, value) => {
    setBrackets((prev) => prev.map((b, idx) => (idx === i ? { ...b, [field]: Number(value) } : b)));
  };

  const addBracket = () => setBrackets((prev) => [...prev, { marks: 2, count: 1 }]);
  const removeBracket = (i) => setBrackets((prev) => prev.filter((_, idx) => idx !== i));

  const handleSave = async () => {
    if (!examId) return;
    setSaving(true);
    setSaved(false);
    try {
      await setExamPattern(examId, {
        question_brackets: brackets,
        total_marks: totalMarks ? Number(totalMarks) : undefined,
        default_answer_style: answerStyle || undefined,
      });
      setSaved(true);
    } catch (err) {
      alert(err.response?.data?.detail || 'Failed to save exam pattern');
    }
    setSaving(false);
  };

  return (
    <div style={{ marginTop: '20px', padding: '16px', backgroundColor: '#fff', borderRadius: '8px' }}>
      <h3>📋 Exam Pattern (optional)</h3>
      <p style={{ fontSize: '13px', color: '#777', marginTop: 0 }}>
        Describe your exam's marks-per-question breakdown to get marks-aware answers while learning.
      </p>
      {brackets.map((b, i) => (
        <div key={i} style={{ display: 'flex', alignItems: 'center', gap: '8px', marginBottom: '6px' }}>
          <input type="number" min="1" value={b.marks} onChange={(e) => updateBracket(i, 'marks', e.target.value)} style={{ width: '60px' }} />
          <span style={{ fontSize: '13px' }}>marks ×</span>
          <input type="number" min="1" value={b.count} onChange={(e) => updateBracket(i, 'count', e.target.value)} style={{ width: '60px' }} />
          <span style={{ fontSize: '13px' }}>questions</span>
          <button onClick={() => removeBracket(i)} style={{ marginLeft: '4px' }}>✕</button>
        </div>
      ))}
      <button onClick={addBracket} style={{ marginTop: '4px' }}>+ Add bracket</button>

      <div style={{ marginTop: '12px', display: 'flex', gap: '12px', alignItems: 'center', flexWrap: 'wrap' }}>
        <label style={{ fontSize: '13px' }}>
          Total marks: <input type="number" value={totalMarks} onChange={(e) => setTotalMarks(e.target.value)} style={{ width: '70px' }} />
        </label>
        <label style={{ fontSize: '13px' }}>
          Default style:{' '}
          <select value={answerStyle} onChange={(e) => setAnswerStyle(e.target.value)}>
            <option value="">—</option>
            <option value="concise">Concise</option>
            <option value="detailed">Detailed</option>
            <option value="step_by_step">Step-by-step</option>
          </select>
        </label>
        <button onClick={handleSave} disabled={saving || !examId}>{saving ? 'Saving…' : 'Save Pattern'}</button>
        {saved && <span style={{ color: '#4caf50', fontSize: '13px' }}>✓ Saved</span>}
      </div>
    </div>
  );
}

function StatCard({ label, value }) {
  return (
    <div style={{ padding: '20px', backgroundColor: '#fff', borderRadius: '8px', boxShadow: '0 1px 3px rgba(0,0,0,0.1)' }}>
      <div style={{ fontSize: '12px', color: '#888' }}>{label}</div>
      <div style={{ fontSize: '28px', fontWeight: 'bold', marginTop: '8px' }}>{value}</div>
    </div>
  );
}

export default Planner;
