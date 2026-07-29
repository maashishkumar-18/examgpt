import React, { useState, useEffect, useCallback } from 'react';
import { generateRevisionPack, generateFlashcards, generateKeywords, listRevisionPacks } from '../api';

function Revision() {
  const [pack, setPack] = useState(null);
  const [flashcards, setFlashcards] = useState([]);
  const [keywordsOnly, setKeywordsOnly] = useState(null);
  const [topicIds, setTopicIds] = useState('');
  const [packSize, setPackSize] = useState('30min');
  const [loading, setLoading] = useState(false);
  const [pastPacks, setPastPacks] = useState([]);

  const loadPastPacks = useCallback(() => {
    listRevisionPacks({ limit: 10 }).then((res) => setPastPacks(res.data.packs || [])).catch(() => {});
  }, []);

  useEffect(() => { loadPastPacks(); }, [loadPastPacks]);

  const parsedTopicIds = () => (topicIds ? topicIds.split(',').map((s) => s.trim()).filter(Boolean) : []);

  const handleGeneratePack = async () => {
    setLoading(true);
    try {
      const res = await generateRevisionPack({
        size: packSize,
        topic_ids: parsedTopicIds().length ? parsedTopicIds() : null,
      });
      setPack(res.data);
      setFlashcards(res.data.flashcards || []);
      setKeywordsOnly(null);
      loadPastPacks();
    } catch (err) {
      alert(err.response?.data?.detail || 'Failed to generate pack');
    }
    setLoading(false);
  };

  const handleGenerateFlashcards = async () => {
    if (!topicIds) return;
    setLoading(true);
    try {
      const res = await generateFlashcards({
        topic_ids: parsedTopicIds(),
        max_cards: 10,
      });
      setFlashcards(res.data.flashcards || []);
    } catch (err) {
      alert(err.response?.data?.detail || 'Failed to generate flashcards');
    }
    setLoading(false);
  };

  const handleGenerateKeywords = async () => {
    if (!parsedTopicIds().length) return;
    setLoading(true);
    try {
      const res = await generateKeywords(parsedTopicIds());
      setKeywordsOnly(res.data.keywords || []);
      setPack(null);
    } catch (err) {
      alert(err.response?.data?.detail || 'Failed to generate keywords');
    }
    setLoading(false);
  };

  return (
    <div>
      <h1>Revision</h1>

      <div style={{ marginTop: '20px', padding: '16px', backgroundColor: '#fff', borderRadius: '8px' }}>
        <h3>Generate Revision Pack</h3>
        <input
          placeholder="Topic IDs (comma-separated, or leave empty for auto)"
          value={topicIds}
          onChange={(e) => setTopicIds(e.target.value)}
          style={{ width: '300px' }}
        />
        <select value={packSize} onChange={(e) => setPackSize(e.target.value)} style={{ marginLeft: '8px' }}>
          <option value="10min">10 Minutes (keyword-centric)</option>
          <option value="30min">30 Minutes</option>
          <option value="1hour">1 Hour</option>
        </select>
        <button onClick={handleGeneratePack} disabled={loading} style={{ marginLeft: '8px' }}>
          Generate Pack
        </button>
        <button onClick={handleGenerateFlashcards} disabled={loading || !topicIds} style={{ marginLeft: '8px' }}>
          Flashcards Only
        </button>
        <button onClick={handleGenerateKeywords} disabled={loading || !topicIds} style={{ marginLeft: '8px' }}>
          Keywords Only
        </button>
      </div>

      {pack && (
        <div style={{ marginTop: '20px' }}>
          <h3>📝 Revision Notes {pack.pack_size === '10min' && <span style={{ fontSize: '13px', fontWeight: 'normal', color: '#888' }}>(keyword-centric)</span>}</h3>
          <div style={{ padding: '16px', backgroundColor: '#fff', borderRadius: '8px', whiteSpace: 'pre-wrap' }}>
            {pack.notes}
          </div>

          {pack.keywords?.length > 0 && (
            <div style={{ marginTop: '16px' }}>
              <h3>🔑 Keywords</h3>
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: '8px' }}>
                {pack.keywords.map((kw, i) => (
                  <span key={i} style={{ padding: '4px 12px', backgroundColor: '#e3f2fd', borderRadius: '16px', fontSize: '14px' }}>
                    {kw}
                  </span>
                ))}
              </div>
            </div>
          )}

          {pack.key_formulas?.length > 0 && (
            <div style={{ marginTop: '16px' }}>
              <h3>📐 Formulas</h3>
              <ul>
                {pack.key_formulas.map((f, i) => <li key={i}>{f}</li>)}
              </ul>
            </div>
          )}
        </div>
      )}

      {keywordsOnly && (
        <div style={{ marginTop: '20px' }}>
          <h3>🔑 Keywords ({keywordsOnly.length})</h3>
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: '8px' }}>
            {keywordsOnly.map((kw, i) => (
              <span key={i} style={{ padding: '4px 12px', backgroundColor: '#e3f2fd', borderRadius: '16px', fontSize: '14px' }}>
                {kw}
              </span>
            ))}
          </div>
        </div>
      )}

      {flashcards.length > 0 && (
        <div style={{ marginTop: '20px' }}>
          <h3>🃏 Flashcards ({flashcards.length})</h3>
          {flashcards.map((fc, i) => (
            <details key={i} style={{ marginBottom: '8px', padding: '12px', backgroundColor: '#fff', borderRadius: '8px' }}>
              <summary style={{ fontWeight: 'bold', cursor: 'pointer' }}>{fc.front}</summary>
              <p style={{ marginTop: '8px', padding: '8px', backgroundColor: '#f0f0f0', borderRadius: '4px' }}>{fc.back}</p>
            </details>
          ))}
        </div>
      )}

      {pastPacks.length > 0 && (
        <div style={{ marginTop: '32px' }}>
          <h3>📚 Previous Revision Packs</h3>
          <table style={{ width: '100%', borderCollapse: 'collapse' }}>
            <thead>
              <tr style={{ borderBottom: '1px solid #ddd' }}>
                <th style={{ textAlign: 'left', padding: '8px' }}>Size</th>
                <th style={{ textAlign: 'left', padding: '8px' }}>Topics</th>
                <th style={{ textAlign: 'left', padding: '8px' }}>Flashcards</th>
                <th style={{ textAlign: 'left', padding: '8px' }}>Keywords</th>
                <th style={{ textAlign: 'left', padding: '8px' }}>Created</th>
              </tr>
            </thead>
            <tbody>
              {pastPacks.map((p) => (
                <tr key={p.pack_id} style={{ borderBottom: '1px solid #eee' }}>
                  <td style={{ padding: '8px' }}>{p.pack_size}</td>
                  <td style={{ padding: '8px' }}>{p.topics_covered?.join(', ')}</td>
                  <td style={{ padding: '8px' }}>{p.flashcard_count}</td>
                  <td style={{ padding: '8px' }}>{p.keyword_count}</td>
                  <td style={{ padding: '8px' }}>{p.created_at ? new Date(p.created_at).toLocaleString() : '—'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

export default Revision;
