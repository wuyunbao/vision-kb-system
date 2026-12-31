import React, { useState } from 'react';
import { useForm } from 'react-hook-form';
import { loginPage } from 'librechat-data-provider';
import { useNavigate, useOutletContext, useLocation } from 'react-router-dom';
import { useRegisterUserMutation } from 'librechat-data-provider/react-query';
import { SecretInput, Spinner, Button, Input, floatingLabel } from '@librechat/client';
import type { TError } from 'librechat-data-provider';
import type { TLoginLayoutContext } from '~/common';
import { useLocalize } from '~/hooks';
import { ErrorMessage } from './ErrorMessage';
import LegalConsent from './LegalConsent';

type TFixedUsernameRegister = {
  username: string;
  password: string;
  confirm_password: string;
};

const Registration: React.FC = () => {
  const navigate = useNavigate();
  const localize = useLocalize();
  const { startupConfig, startupConfigError, isFetching } = useOutletContext<TLoginLayoutContext>();
  const {
    watch,
    register,
    handleSubmit,
    formState: { errors },
  } = useForm<TFixedUsernameRegister>({ mode: 'onChange' });
  const password = watch('password');

  const [errorMessage, setErrorMessage] = useState<string>('');
  const [isSubmitting, setIsSubmitting] = useState(false);
  const location = useLocation();
  const token = new URLSearchParams(location.search).get('token');

  const registerUser = useRegisterUserMutation({
    onMutate: () => setIsSubmitting(true),
    onSuccess: () => {
      setIsSubmitting(false);
      navigate('/c/new', { replace: true });
    },
    onError: (error: unknown) => {
      setIsSubmitting(false);
      setErrorMessage((error as TError).response?.data?.message ?? '注册失败');
    },
  });

  if (!isFetching && startupConfig && startupConfig.registrationEnabled === false) {
    return (
      <div className="mt-4 space-y-4 text-center">
        <div className="border-border-medium bg-surface-secondary text-text-secondary rounded-xl border p-4 text-xs leading-relaxed">
          当前系统已关闭公开自助注册，所有登录用户名均由系统管理员在「管理后台 → 用户权限」中统一创建与分配。
        </div>
        <a
          href={loginPage()}
          className="bg-surface-inverted text-text-inverted inline-flex h-10 w-full items-center justify-center rounded-lg text-sm font-medium hover:opacity-90"
        >
          返回用户名登录
        </a>
      </div>
    );
  }

  return (
    <>
      {errorMessage && (
        <ErrorMessage data-testid="registration-error">{errorMessage}</ErrorMessage>
      )}
      {!startupConfigError && !isFetching && (
        <>
          <form
            className="mt-6 space-y-4"
            aria-label="Registration form"
            method="POST"
            onSubmit={handleSubmit((data) => {
              const fixed = data.username.trim().toLowerCase();
              registerUser.mutate({
                name: fixed,
                username: fixed,
                email: `${fixed}@visionkb.local`,
                password: data.password,
                confirm_password: data.confirm_password,
                token: token ?? undefined,
              });
            })}
          >
            <div>
              <div className="relative">
                <Input
                  colorTransition
                  id="username"
                  data-testid="username"
                  type="text"
                  autoComplete="username"
                  placeholder=" "
                  aria-label="用户名"
                  aria-invalid={!!errors.username}
                  variant="floating"
                  {...register('username', {
                    required: '请输入用户名',
                    pattern: {
                      value: /^[a-zA-Z0-9_.-]{3,32}$/,
                      message: '仅限 3～32 位字母、数字、下划线(_)、点(.)或连字符(-)',
                    },
                  })}
                />
                <label htmlFor="username" className={floatingLabel}>
                  用户名（固定唯一账号，注册后不可修改）
                </label>
              </div>
              {errors.username && (
                <span role="alert" className="text-text-destructive mt-1 block text-xs">
                  {errors.username.message}
                </span>
              )}
            </div>

            <div>
              <SecretInput
                colorTransition
                id="password"
                data-testid="password"
                autoComplete="new-password"
                variant="floating"
                placeholder=" "
                label={localize('com_auth_password')}
                aria-invalid={!!errors.password}
                {...register('password', {
                  required: localize('com_auth_password_required'),
                  minLength: {
                    value: startupConfig?.minPasswordLength || 8,
                    message: localize('com_auth_password_min_length'),
                  },
                  maxLength: { value: 128, message: localize('com_auth_password_max_length') },
                })}
              />
              {errors.password && (
                <span role="alert" className="text-text-destructive mt-1 block text-xs">
                  {errors.password.message}
                </span>
              )}
            </div>

            <div>
              <SecretInput
                colorTransition
                id="confirm_password"
                data-testid="confirm_password"
                autoComplete="new-password"
                variant="floating"
                placeholder=" "
                label={localize('com_auth_password_confirm')}
                aria-invalid={!!errors.confirm_password}
                {...register('confirm_password', {
                  validate: (val) => val === password || localize('com_auth_password_not_match'),
                })}
              />
              {errors.confirm_password && (
                <span role="alert" className="text-text-destructive mt-1 block text-xs">
                  {errors.confirm_password.message}
                </span>
              )}
            </div>

            <Button
              type="submit"
              disabled={isSubmitting}
              variant="submit"
              aria-label="Submit registration"
              className="h-11 w-full"
            >
              {isSubmitting ? <Spinner /> : '创建账号'}
            </Button>
          </form>
          <LegalConsent startupConfig={startupConfig} />
          <p className="text-text-secondary my-4 text-center text-sm font-light">
            {localize('com_auth_already_have_account')}{' '}
            <a
              href={loginPage()}
              aria-label="Login"
              className="text-accent-primary hover:text-accent-primary-hover inline-flex p-1 text-sm font-medium hover:underline"
            >
              {localize('com_auth_login')}
            </a>
          </p>
        </>
      )}
    </>
  );
};

export default Registration;
