import numpy as np
from sklearn.linear_model import LinearRegression

# Dummy training dataset
X = np.array([[20, 30], [50, 60], [80, 85], [95, 98]])
y = np.array([0, 1, 2, 2])  # 0=Down, 1=Stable, 2=Up

model = LinearRegression()
model.fit(X, y)

def predict_scaling(cpu, memory):
    prediction = model.predict([[cpu, memory]])[0]

    if prediction >= 1.5:
        return "Scale Up"
    elif prediction <= 0.5:
        return "Scale Down"
    else:
        return "Stable"
    return "Stable"  # Fallback