import { Navigate, useLocation } from 'react-router-dom';
import Performance from './Performance';

export default function TrackRecord() {
  const { hash, pathname, search } = useLocation();
  if (hash === '#forecasts') {
    return <Navigate replace to={{ pathname, search, hash: '#fundamentals' }} />;
  }
  return <Performance />;
}
