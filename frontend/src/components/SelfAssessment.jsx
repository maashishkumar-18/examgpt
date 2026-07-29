import React, { useState, useEffect, useCallback } from 'react';
import { getSelfAssessmentQuestions, submitSelfAssessment, skipSelfAssessment } from '../api';

function SelfAssessment({ onContinue }) {
  const [questions, setQuestions] = useState([]);
  const [scale, setScale] = useState([]);
  const [answers, setAnswers] = useState({}); // { topic_id: level }
  const [loading, setLoading] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState(null);

  const load = useCallback(() => {
    setLoading(true);
    setError(null);
    return getSelfAssessmentQuestions()
      .then((res) => {
        setQuestions(res.data.questions || []);
        setScale(res.data.scale || []);
      })
      .catch((err) => setError(err.response?.data?.detail || 'Failed to load self-assessment questions'))
      .finally(() => setLoading(false));
  }, []);

  useEffect(() => { load(); }, [load]);

  const handleRate = (topicId, level) => {
    setAnswers((prev) => ({ ...prev, [topicId]: level }));
  };

  const handleSubmit = async () => {
    setSubmitting(true);
    try {
      await submitSelfAssessment(answers);
      if (onContinue) onContinue();
    } catch (err) {
      alert(err.response?.data?.detail || 'Failed to submit self-assessment');
    }
    setSubmitting(false);
  };

  const handleSkip = async () => {
    setSubmitting(true);
    try {
      await skipSelfAssessment();
      if (onContinue) onContinue();
    } catch (err) {
      alert(err.response?.data?.detail || 'Failed to skip self-assessment');
    }
    setSubmitting(false);
  };

  if (loading) return <div>Loading self-assessment...</div>;

  const answeredCount = Object.keys(answers).length;

  return (
    <div>
      <h1>Self-Assessment</h1>
      <p style={{ color: '#666' }}>
        Rate your current knowledge of each topic. This helps prioritize what to study first —
        entirely optional, and you can answer as many or as few topics as you like.
      </p>

      {error && (
        <div style={{ marginTop: '16px', padding: '12px 16px', backgroundColor: '#f8d7da', borderRadius: '8px', color: '#721c24' }}>
          {error}
        </div>
      )}

      {!error && questions.length === 0 && <p>No topics to assess yet.</p>}

      {questions.map((q) => (
        <div key={q.topic_id} style={{ marginTop: '16px', padding: '16px', backgroundColor: '#fff', borderRadius: '8px' }}>
          <div style={{ fontWeight: 'bold', marginBottom: '10px' }}>
            {q.topic_name}{q.chapter ? ` (${q.chapter})` : ''}
          </div>
          <div style={{ display: 'flex', gap: '12px', flexWrap: 'wrap' }}>
            {scale.map((opt) => (
              <label
                key={opt.level}
                style={{
                  display: 'flex', alignItems: 'center', gap: '6px', padding: '6px 10px',
                  border: '1px solid #ddd', borderRadius: '6px', cursor: 'pointer',
                  backgroundColor: answers[q.topic_id] === opt.level ? '#e3f2fd' : 'transparent',
                  fontSize: '13px', maxWidth: '220px',
                }}
                title={opt.label}
              >
                <input
                  type="radio"
                  name={`topic-${q.topic_id}`}
                  checked={answers[q.topic_id] === opt.level}
                  onChange={() => handleRate(q.topic_id, opt.level)}
                />
                {opt.level}. {opt.label.split(' — ')[0]}
              </label>
            ))}
          </div>
        </div>
      ))}

      {questions.length > 0 && (
        <div style={{ marginTop: '24px', textAlign: 'right', display: 'flex', justifyContent: 'flex-end', gap: '8px' }}>
          <button
            onClick={handleSkip}
            disabled={submitting}
            style={{ padding: '10px 20px', backgroundColor: '#eee', color: '#333', border: 'none', borderRadius: '6px', cursor: 'pointer' }}
          >
            Skip Self-Assessment
          </button>
          <button
            onClick={handleSubmit}
            disabled={submitting}
            style={{ padding: '10px 20px', backgroundColor: '#e94560', color: '#fff', border: 'none', borderRadius: '6px', fontWeight: 'bold', cursor: 'pointer' }}
          >
            {submitting ? 'Submitting...' : `Submit (${answeredCount}/${questions.length} rated) →`}
          </button>
        </div>
      )}
    </div>
  );
}

export default SelfAssessment;
