import React, { useState, useEffect, useCallback, useRef } from 'react';
import { listDocuments, uploadDocument, deleteDocument, getDocumentStatus } from '../api';

const PENDING_STATUSES = new Set(['pending', 'processing']);

const ZONES = [
  {
    type: 'study_material',
    title: 'Study Material',
    required: true,
    description: 'The textbooks, slides, or notes you\'ll actually learn from. At least one is required before a plan can be generated.',
  },
  {
    type: 'syllabus',
    title: 'Syllabus (optional)',
    required: false,
    description: 'If you upload your official syllabus, the study plan is built from its exact topic structure instead of being inferred from the study material.',
  },
  {
    type: 'sample_questions',
    title: 'PYQs / Assignments / Sample Questions (optional)',
    required: false,
    description: 'Previous-year questions, assignments, or sample papers — used to weight topics by how often they\'re actually asked, and to generate exam-ready answers while learning.',
  },
];

function Documents({ onContinue }) {
  const [docs, setDocs] = useState([]);
  const pollTimer = useRef(null);

  const loadDocs = useCallback(() => {
    return listDocuments({ limit: 100 }).then((res) => {
      const list = res.data.documents || [];
      setDocs(list);
      return list;
    }).catch(console.error);
  }, []);

  // Poll while any document is still pending/processing so status/chunks
  // reflect ingestion progress instead of going stale after upload.
  useEffect(() => {
    loadDocs();
    return () => clearTimeout(pollTimer.current);
  }, [loadDocs]);

  useEffect(() => {
    const stillPending = docs.some((d) => PENDING_STATUSES.has(d.status));
    if (!stillPending) return undefined;
    pollTimer.current = setTimeout(() => {
      docs
        .filter((d) => PENDING_STATUSES.has(d.status))
        .forEach((d) => {
          getDocumentStatus(d.document_id).catch(() => {});
        });
      loadDocs();
    }, 3000);
    return () => clearTimeout(pollTimer.current);
  }, [docs, loadDocs]);

  const handleDelete = async (docId) => {
    if (!window.confirm('Delete this document?')) return;
    await deleteDocument(docId);
    loadDocs();
  };

  const hasCompletedStudyMaterial = docs.some((d) => d.document_type === 'study_material' && d.status === 'completed');

  return (
    <div>
      <h1>Documents</h1>

      {ZONES.map((zone) => (
        <UploadZone key={zone.type} zone={zone} onUploaded={loadDocs} />
      ))}

      <div style={{ marginTop: '24px' }}>
        <h3>Uploaded Documents</h3>
        {docs.length === 0 ? (
          <p>No documents uploaded yet.</p>
        ) : (
          <table style={{ width: '100%', borderCollapse: 'collapse' }}>
            <thead>
              <tr style={{ borderBottom: '1px solid #ddd' }}>
                <th style={{ textAlign: 'left', padding: '8px' }}>Filename</th>
                <th style={{ textAlign: 'left', padding: '8px' }}>Type</th>
                <th style={{ textAlign: 'left', padding: '8px' }}>Course</th>
                <th style={{ textAlign: 'left', padding: '8px' }}>Status</th>
                <th style={{ textAlign: 'left', padding: '8px' }}>Chunks</th>
                <th style={{ textAlign: 'left', padding: '8px' }}>Actions</th>
              </tr>
            </thead>
            <tbody>
              {docs.map((doc) => (
                <tr key={doc.document_id} style={{ borderBottom: '1px solid #eee' }}>
                  <td style={{ padding: '8px' }}>{doc.filename}</td>
                  <td style={{ padding: '8px' }}>{ZONE_LABEL[doc.document_type] || doc.document_type}</td>
                  <td style={{ padding: '8px' }}>{doc.course_name || '—'}</td>
                  <td style={{ padding: '8px' }}>{doc.status}</td>
                  <td style={{ padding: '8px' }}>{doc.chunks_created || '—'}</td>
                  <td style={{ padding: '8px' }}>
                    <button onClick={() => handleDelete(doc.document_id)}>Delete</button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>

      {onContinue && (
        <div style={{ marginTop: '24px', textAlign: 'right' }}>
          <button
            onClick={onContinue}
            disabled={!hasCompletedStudyMaterial}
            title={hasCompletedStudyMaterial ? '' : 'Wait for at least one study material document to finish processing'}
            style={{
              padding: '10px 20px',
              backgroundColor: hasCompletedStudyMaterial ? '#e94560' : '#ccc',
              color: '#fff',
              border: 'none',
              borderRadius: '6px',
              fontWeight: 'bold',
              cursor: hasCompletedStudyMaterial ? 'pointer' : 'not-allowed',
            }}
          >
            Continue to Study Plan →
          </button>
        </div>
      )}
    </div>
  );
}

const ZONE_LABEL = {
  study_material: 'Study Material',
  syllabus: 'Syllabus',
  sample_questions: 'Sample Qs',
};

function UploadZone({ zone, onUploaded }) {
  const [file, setFile] = useState(null);
  const [courseName, setCourseName] = useState('');
  const [chapterTitle, setChapterTitle] = useState('');
  const [uploading, setUploading] = useState(false);
  const inputRef = useRef(null);

  const handleUpload = async () => {
    if (!file) return;
    setUploading(true);
    try {
      await uploadDocument(file, courseName, chapterTitle, zone.type);
      setFile(null);
      setCourseName('');
      setChapterTitle('');
      if (inputRef.current) inputRef.current.value = '';
      onUploaded();
    } catch (err) {
      alert('Upload failed: ' + (err.response?.data?.detail || err.message));
    }
    setUploading(false);
  };

  return (
    <div style={{ marginTop: '16px', padding: '16px', backgroundColor: '#fff', borderRadius: '8px', border: zone.required ? '1px solid #e94560' : '1px solid #eee' }}>
      <h3 style={{ margin: 0 }}>{zone.title}{zone.required ? ' *' : ''}</h3>
      <p style={{ margin: '6px 0 12px', fontSize: '13px', color: '#777' }}>{zone.description}</p>
      <input ref={inputRef} type="file" accept=".pdf,.pptx,.docx" onChange={(e) => setFile(e.target.files[0])} />
      <input placeholder="Course Name" value={courseName} onChange={(e) => setCourseName(e.target.value)} style={{ marginLeft: '8px' }} />
      <input placeholder="Chapter Title" value={chapterTitle} onChange={(e) => setChapterTitle(e.target.value)} style={{ marginLeft: '8px' }} />
      <button onClick={handleUpload} disabled={!file || uploading} style={{ marginLeft: '8px' }}>
        {uploading ? 'Uploading...' : 'Upload'}
      </button>
    </div>
  );
}

export default Documents;
