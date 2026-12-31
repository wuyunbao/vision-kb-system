import { render, screen } from '@testing-library/react';
import ChangeEmail from '../ChangeEmail';

jest.mock('~/hooks', () => ({
  useAuthContext: () => ({ user: { username: 'engineer01', email: 'engineer01@visionkb.local' } }),
}));

describe('ChangeEmail (fixed username lock)', () => {
  it('renders fixed username as read-only and exposes no editable email trigger', () => {
    render(<ChangeEmail />);
    expect(screen.getByText('登录用户名')).toBeInTheDocument();
    expect(screen.getByText('engineer01')).toBeInTheDocument();
    expect(screen.getByText('固定不可修改')).toBeInTheDocument();
    expect(screen.queryByRole('button')).not.toBeInTheDocument();
  });
});
