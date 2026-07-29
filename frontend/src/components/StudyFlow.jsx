import React, { useState, useEffect, useCallback } from 'react';
import Documents from './Documents';
import Planner from './Planner';
import SelfAssessment from './SelfAssessment';
import Learning from './Learning';
import Revision from './Revision';
import { listDocuments, getActiveExam } from '../api';

const STEPS = [
  { key: 'upload', label: '1. Upload Documents' },
  { key: 'plan', label: '2. Study Plan' },
  { key: 'self_assessment', label: '3. Self-Assessment' },
  { key: 'learn', label: '4. Learn' },
  { key: 'revise', label: '5. Revise' },
];

// Stages beyond self-assessment where learning material already exists —
// gates 'learn'/'revise' together (revision is deliberately NOT gated on
// a separate "100% complete" signal: it's also used mid-study for
// weak/overdue topics, so it unlocks alongside learning).
const PAST_SELF_ASSESSMENT = new Set(['learning', 'revision', 'completed']);

function StudyFlow() {
  const [step, setStep] = useState('upload');
  const [unlocked, setUnlocked] = useState({ upload: true, plan: false, self_assessment: false, learn: false, revise: false });
  const [loading, setLoading] = useState(true);

  const refreshUnlocks = useCallback(async () => {
    let hasCompletedDoc = false;
    try {
      const docsRes = await listDocuments({ document_type: 'study_material' });
      hasCompletedDoc = (docsRes.data.documents || []).some((d) => d.status === 'completed');
    } catch {
      // no documents yet
    }

    let stage = 'uploading';
    try {
      const exam = await getActiveExam();
      stage = exam?.current_stage || 'uploading';
    } catch {
      // no active exam yet
    }

    const pastSelfAssessment = PAST_SELF_ASSESSMENT.has(stage);
    const next = {
      upload: true,
      plan: hasCompletedDoc,
      // Server is the source of truth for this transition (Exam.current_stage) —
      // reached once a plan actually exists, not guessed from client-side polling.
      self_assessment: stage === 'self_assessment' || pastSelfAssessment,
      learn: pastSelfAssessment,
      revise: pastSelfAssessment,
      stage,
    };
    setUnlocked(next);
    return next;
  }, []);

  useEffect(() => {
    refreshUnlocks().then((next) => {
      if (next.learn) setStep('learn');
      else if (next.self_assessment) setStep('self_assessment');
      else if (next.plan) setStep('plan');
      setLoading(false);
    });
  }, [refreshUnlocks]);

  const goToStep = (key) => {
    if (unlocked[key]) setStep(key);
  };

  const advanceTo = async (nextKey) => {
    await refreshUnlocks();
    setStep(nextKey);
  };

  if (loading) return <div>Loading your study progress...</div>;

  return (
    <div>
      <div
        style={{
          display: 'flex',
          gap: '8px',
          marginBottom: '24px',
          borderBottom: '1px solid #ddd',
          paddingBottom: '16px',
          flexWrap: 'wrap',
        }}
      >
        {STEPS.map((s) => (
          <button
            key={s.key}
            onClick={() => goToStep(s.key)}
            disabled={!unlocked[s.key]}
            style={{
              padding: '8px 16px',
              border: 'none',
              borderRadius: '6px',
              backgroundColor: step === s.key ? '#e94560' : unlocked[s.key] ? '#eee' : '#f5f5f5',
              color: step === s.key ? '#fff' : unlocked[s.key] ? '#333' : '#bbb',
              cursor: unlocked[s.key] ? 'pointer' : 'not-allowed',
              fontWeight: step === s.key ? 'bold' : 'normal',
            }}
          >
            {s.label}
          </button>
        ))}
      </div>

      {step === 'upload' && <Documents onContinue={() => advanceTo('plan')} />}
      {step === 'plan' && <Planner onContinue={() => advanceTo('self_assessment')} />}
      {step === 'self_assessment' && <SelfAssessment onContinue={() => advanceTo('learn')} />}
      {step === 'learn' && (
        <Learning onTopicCompleted={refreshUnlocks} onAllTopicsDone={() => advanceTo('revise')} />
      )}
      {step === 'revise' && <Revision />}
    </div>
  );
}

export default StudyFlow;
