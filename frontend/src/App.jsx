import React, { useState, useEffect } from 'react';
import Layout from './components/Layout';
import Dashboard from './components/Dashboard';
import StudyFlow from './components/StudyFlow';
import Progress from './components/Progress';

const PAGES = {
  dashboard: 'dashboard',
  study: 'study',
  progress: 'progress',
};

function App() {
  const [currentPage, setCurrentPage] = useState(PAGES.dashboard);
  const [profile, setProfile] = useState(null);
  // Bumped on every exam switch/creation so the page below remounts from
  // scratch via `key` — otherwise components would keep showing the
  // previous Exam's documents/plan/session state in their local useState
  // until their own effects happened to re-fetch.
  const [examVersion, setExamVersion] = useState(0);

  useEffect(() => {
    import('./api').then(({ getProfile }) => {
      getProfile()
        .then((res) => setProfile(res.data))
        .catch(() => setProfile({ display_name: 'Student', profile_id: 'default' }));
    });
  }, []);

  const handleExamChange = () => {
    setExamVersion((v) => v + 1);
    setCurrentPage(PAGES.dashboard);
  };

  const renderPage = () => {
    switch (currentPage) {
      case PAGES.dashboard:
        return <Dashboard profile={profile} onNavigate={setCurrentPage} pages={PAGES} />;
      case PAGES.study:
        return <StudyFlow />;
      case PAGES.progress:
        return <Progress />;
      default:
        return <Dashboard profile={profile} onNavigate={setCurrentPage} pages={PAGES} />;
    }
  };

  return (
    <Layout
      profile={profile}
      currentPage={currentPage}
      onNavigate={setCurrentPage}
      pages={PAGES}
      onExamChange={handleExamChange}
    >
      <div key={examVersion}>{renderPage()}</div>
    </Layout>
  );
}

export default App;